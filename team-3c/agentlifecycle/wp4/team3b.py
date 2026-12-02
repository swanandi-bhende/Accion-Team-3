"""Team 3B asynchronous execution adapter with durable submission callbacks.

The authentication, input-hash and proof-verification payload formats are
based on the currently available Team 3B handoff and remain subject to
confirmation against the live API contract.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import inspect
import json
import time
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Mapping, Protocol

import httpx


class MessageSigner(Protocol):
    wallet_address: str

    def sign_message(self, message: str) -> str | Awaitable[str]: ...


@dataclass(frozen=True)
class Team3BConfig:
    inference_url: str
    verification_url: str
    wallet_address: str
    poll_interval_seconds: float = 5.0
    job_timeout_seconds: float = 150.0
    request_timeout_seconds: float = 20.0
    proof_policy: str = "at_least_one"


class Team3BError(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        code: str | None = None,
        safe_to_retry: bool = False,
        outcome_uncertain: bool = False,
    ):
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.safe_to_retry = safe_to_retry
        self.outcome_uncertain = outcome_uncertain


class Team3BExecutionDispatcher:
    def __init__(
        self,
        config: Team3BConfig,
        signer: MessageSigner,
        event_writer,
        *,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        if signer.wallet_address.lower() != config.wallet_address.lower():
            raise ValueError("Configured wallet and signer wallet do not match")
        if config.proof_policy not in {"tee", "zkml", "at_least_one"}:
            raise ValueError("proof_policy must be tee, zkml, or at_least_one")

        self.config = config
        self.signer = signer
        self.event_writer = event_writer
        self._client = client
        self._owns_client = client is None

    async def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=self.config.request_timeout_seconds
            )
        return self._client

    async def _sign(self, message: str) -> str:
        result = self.signer.sign_message(message)
        if inspect.isawaitable(result):
            result = await result

        if not isinstance(result, str) or not result.startswith("0x"):
            raise Team3BError(
                "Wallet signer must return a 0x-prefixed EIP-191 signature",
                safe_to_retry=False,
            )
        return result

    async def _challenge(self, task_id: str) -> dict[str, Any]:
        try:
            response = await (
                await self._http()
            ).post(
                f"{self.config.inference_url.rstrip('/')}/challenges",
                json={
                    "task_id": task_id,
                    "wallet_address": self.config.wallet_address,
                },
            )
        except (httpx.TimeoutException, httpx.NetworkError) as exc:
            raise Team3BError(
                f"Challenge request failed before job submission: {exc}",
                safe_to_retry=True,
            ) from exc

        self._raise(response, "challenge request", before_submission=True)

        try:
            challenge = response.json()
        except ValueError as exc:
            raise Team3BError(
                "Team 3B returned an unreadable challenge response"
            ) from exc

        for field in ("nonce", "expires_at", "message"):
            if field not in challenge:
                raise Team3BError(
                    f"Team 3B challenge response missing {field}"
                )

        signature = await self._sign(str(challenge["message"]))

        return {
            "wallet_address": self.config.wallet_address,
            "nonce": challenge["nonce"],
            "expires_at": challenge["expires_at"],
            "signature": signature,
        }

    async def _read_headers(self, task_id: str) -> dict[str, str]:
        auth = await self._challenge(task_id)
        return {
            "X-Wallet-Address": str(auth["wallet_address"]),
            "X-Challenge-Nonce": str(auth["nonce"]),
            "X-Challenge-Expires-At": str(auth["expires_at"]),
            "X-Challenge-Signature": str(auth["signature"]),
        }

    async def dispatch(self, task) -> dict[str, Any]:
        return await self.dispatch_with_tracking(task)

    async def dispatch_with_tracking(
        self,
        task,
        *,
        on_submitted: Callable[
            [str, str], Awaitable[None]
        ] | None = None,
    ) -> dict[str, Any]:
        task_id, encoded, input_hash, model_field, model_value = (
            self._prepare_task(task)
        )

        auth = await self._challenge(task_id)
        body = {
            "task_id": task_id,
            "input_data": encoded,
            "input_hash": input_hash,
            "authorization": auth,
            model_field: model_value,
        }

        try:
            response = await (
                await self._http()
            ).post(
                f"{self.config.inference_url.rstrip('/')}/jobs",
                json=body,
            )
        except (httpx.TimeoutException, httpx.NetworkError) as exc:
            raise Team3BError(
                f"Job submission outcome is uncertain: {exc}",
                code="submission_outcome_unknown",
                outcome_uncertain=True,
            ) from exc

        self._raise(response, "job submission", before_submission=False)

        try:
            job = response.json()
            job_id = job.get("job_id") or job.get("id")
        except Exception as exc:
            raise Team3BError(
                "Team 3B returned an unreadable submission response",
                code="submission_response_unknown",
                outcome_uncertain=True,
            ) from exc

        if not job_id:
            raise Team3BError(
                "Team 3B submission response did not include a job id",
                code="submission_response_unknown",
                outcome_uncertain=True,
            )

        job_id = str(job_id)

        await self._event(
            "execution_job_submitted",
            task_id,
            job_id=job_id,
            input_hash=input_hash,
            status=job.get("status", "queued"),
        )

        if on_submitted is not None:
            await on_submitted(job_id, input_hash)

        return await self.resume(task, job_id, input_hash=input_hash)

    def _prepare_task(self, task):
        task_id = str(task.task_id)
        context = dict(getattr(task, "market_context", {}) or {})

        model_id = context.get("model_id")
        model_cid = context.get("model_cid")
        encoded = context.get("input_data_base64")

        if bool(model_id) == bool(model_cid):
            raise Team3BError(
                "Provide exactly one of model_id or model_cid in task.market_context"
            )

        if not isinstance(encoded, str):
            raise Team3BError(
                "task.market_context.input_data_base64 is required"
            )

        try:
            raw_input = base64.b64decode(encoded, validate=True)
        except Exception as exc:
            raise Team3BError(
                "input_data_base64 must be valid base64"
            ) from exc

        if not raw_input.startswith(b"\x93NUMPY"):
            raise Team3BError(
                "Team 3B accepts a NumPy .npy tensor, not arbitrary JSON/base64"
            )

        input_hash = hashlib.sha256(raw_input).hexdigest()
        supplied_hash = context.get("input_hash")

        if (
            supplied_hash
            and str(supplied_hash).removeprefix("0x").lower() != input_hash
        ):
            raise Team3BError(
                "Provided input_hash does not match decoded tensor"
            )

        status = str(getattr(task, "status", "")).lower().replace("-", "_")
        if status not in {"inprogress", "in_progress", "accepted"}:
            raise Team3BError(
                "Execution requires accepted/in-progress task (BidAccepted)"
            )

        return (
            task_id,
            encoded,
            input_hash,
            "model_id" if model_id else "model_cid",
            model_id or model_cid,
        )

    async def resume(
        self,
        task,
        job_id: str,
        *,
        input_hash: str | None = None,
    ) -> dict[str, Any]:
        task_id = str(task.task_id)
        deadline = time.monotonic() + min(
            self.config.job_timeout_seconds, 150.0
        )

        while time.monotonic() < deadline:
            try:
                headers = await self._read_headers(task_id)
                response = await (
                    await self._http()
                ).get(
                    f"{self.config.inference_url.rstrip('/')}/jobs/{job_id}",
                    headers=headers,
                )
            except (httpx.TimeoutException, httpx.NetworkError):
                await self._sleep_before_next_poll(deadline)
                continue

            self._raise(response, "job polling", before_submission=False)

            try:
                job = response.json()
            except ValueError as exc:
                raise Team3BError(
                    "Team 3B returned an unreadable job response"
                ) from exc

            returned_task_id = job.get("task_id")
            if returned_task_id and str(returned_task_id) != task_id:
                raise Team3BError(
                    "Polled Team 3B job belongs to a different task"
                )

            status = str(job.get("status", "")).lower()

            if status == "failed":
                error = job.get("error") or {}
                await self._event(
                    "execution_job_failed",
                    task_id,
                    job_id=job_id,
                    error_code=error.get("code"),
                    error_detail=error.get("detail"),
                )
                raise Team3BError(
                    f"Team 3B job failed: {error.get('code')}: "
                    f"{error.get('detail')}",
                    code=str(error.get("code") or "job_failed"),
                )

            if status == "completed":
                receipt = job.get("receipt") or {}
                execution = receipt.get("execution") or {}

                if (
                    not execution.get("input_hash")
                    or not execution.get("output_hash")
                ):
                    raise Team3BError(
                        "Completed receipt is missing execution hashes"
                    )

                receipt_hash = (
                    str(execution["input_hash"])
                    .removeprefix("0x")
                    .lower()
                )

                if input_hash and receipt_hash != input_hash:
                    raise Team3BError(
                        "Receipt input_hash does not match submitted input"
                    )

                proof_results = await self._verify_receipt(
                    task_id, receipt
                )

                if not self._proofs_satisfy_policy(proof_results):
                    raise Team3BError(
                        "Team 3B receipt did not satisfy configured proof policy"
                    )

                await self._event(
                    "execution_job_completed",
                    task_id,
                    job_id=job_id,
                    input_hash=execution.get("input_hash"),
                    output_hash=execution.get("output_hash"),
                    settlement_status=(
                        receipt.get("settlement") or {}
                    ).get("status"),
                )

                return {
                    "task_id": task_id,
                    "job_id": job_id,
                    "status": "completed",
                    "receipt": receipt,
                    "proof_verifications": proof_results,
                    "settlement_status": (
                        receipt.get("settlement") or {}
                    ).get("status"),
                }

            if status not in {"queued", "running"}:
                raise Team3BError(
                    f"Unexpected Team 3B job status: {status or 'missing'}"
                )

            await self._sleep_before_next_poll(
                deadline,
                response=response,
            )

        await self._event(
            "execution_job_timeout",
            task_id,
            job_id=job_id,
        )

        return {
            "task_id": task_id,
            "job_id": job_id,
            "status": "monitoring_timeout",
            "input_hash": input_hash,
            "outcome_uncertain": True,
        }

    async def _sleep_before_next_poll(
        self,
        deadline: float,
        *,
        response: httpx.Response | None = None,
    ) -> None:
        delay = self.config.poll_interval_seconds

        if response is not None:
            retry_after = response.headers.get("Retry-After")
            if retry_after:
                try:
                    delay = max(delay, float(retry_after))
                except ValueError:
                    try:
                        retry_date = parsedate_to_datetime(retry_after)
                        if retry_date.tzinfo is None:
                            retry_date = retry_date.replace(
                                tzinfo=timezone.utc
                            )
                        delay = max(
                            delay,
                            (
                                retry_date
                                - datetime.now(timezone.utc)
                            ).total_seconds(),
                        )
                    except (TypeError, ValueError, OverflowError):
                        pass

        delay = max(0.0, min(delay, 5.0, deadline - time.monotonic()))
        if delay > 0:
            await asyncio.sleep(delay)

    async def _verify_receipt(
        self,
        task_id: str,
        receipt: Mapping[str, Any],
    ) -> list[dict[str, Any]]:
        execution = receipt.get("execution") or {}

        public_inputs = {
            "input_hash": execution.get("input_hash"),
            "output_hash": execution.get("output_hash"),
        }

        checks: list[tuple[str, str | None, dict[str, Any]]] = []

        attestation = receipt.get("attestation") or {}
        if attestation:
            checks.append((
                "tee_attestation",
                json.dumps(attestation, separators=(",", ":")),
                public_inputs,
            ))

        zkml = receipt.get("zkml_proof") or {}
        if zkml:
            proof = zkml.get("proof_bytes")
            zkml_inputs = dict(zkml.get("public_inputs") or {})
            zkml_inputs.update(public_inputs)
            checks.append((
                "zkml_snark",
                json.dumps(zkml, separators=(",", ":")) if proof is not None else None,
                zkml_inputs,
            ))

        if not checks:
            raise Team3BError(
                "Completed receipt contains neither attestation nor zkML proof"
            )

        results = []

        for proof_format, proof_bytes, check_inputs in checks:
            if not proof_bytes:
                raise Team3BError(
                    f"Receipt is missing {proof_format} proof bytes"
                )

            try:
                response = await (
                    await self._http()
                ).post(
                    f"{self.config.verification_url.rstrip('/')}/verify",
                    json={
                        "proof_format": proof_format,
                        "public_inputs": check_inputs,
                        "proof_bytes": proof_bytes,
                    },
                )
            except (httpx.TimeoutException, httpx.NetworkError) as exc:
                raise Team3BError(
                    f"{proof_format} verification request failed: {exc}",
                    outcome_uncertain=True,
                ) from exc

            self._raise(
                response,
                f"{proof_format} verification",
                before_submission=False,
            )

            try:
                result = response.json()
            except ValueError as exc:
                raise Team3BError(
                    f"{proof_format} verification response was unreadable"
                ) from exc

            verified = result.get("result") is True

            item = {
                "proof_format": proof_format,
                "verified": verified,
                "reason_code": result.get("reason_code"),
            }
            results.append(item)

            await self._event(
                "execution_proof_verified",
                task_id,
                proof_format=proof_format,
                verified=verified,
                reason_code=result.get("reason_code"),
            )

        # Any proof supplied and checked must pass. A passing proof cannot
        # conceal another proof that failed verification.
        if any(not item["verified"] for item in results):
            raise Team3BError(
                "At least one supplied Team 3B proof failed verification"
            )

        return results

    def _proofs_satisfy_policy(
        self,
        results: list[dict[str, Any]],
    ) -> bool:
        verified = {
            item["proof_format"]
            for item in results
            if item["verified"]
        }

        if self.config.proof_policy == "tee":
            return "tee_attestation" in verified

        if self.config.proof_policy == "zkml":
            return "zkml_snark" in verified

        return bool(verified)

    async def _event(
        self,
        event_type: str,
        task_id: str,
        **fields: Any,
    ) -> None:
        await self.event_writer.write_event({
            "event_type": event_type,
            "task_id": task_id,
            "environment": "team3b",
            **fields,
        })

    @staticmethod
    def _raise(
        response: httpx.Response,
        operation: str,
        *,
        before_submission: bool,
    ) -> None:
        if response.is_success:
            return

        try:
            payload = response.json()
        except Exception:
            payload = {"detail": response.text[:500]}

        detail = (
            payload.get("detail", payload)
            if isinstance(payload, dict)
            else payload
        )
        code = payload.get("code") if isinstance(payload, dict) else None

        status = response.status_code
        uncertain = status >= 500 and not before_submission

        # Never retry authentication, authorization, conflict or validation
        # failures without first correcting their cause.
        safe = (
            before_submission
            and status >= 500
        ) or status in {408, 425, 429}

        raise Team3BError(
            f"Team 3B {operation} failed ({status}): {detail}",
            status_code=status,
            code=code,
            safe_to_retry=safe and not uncertain,
            outcome_uncertain=uncertain,
        )

    async def aclose(self) -> None:
        if self._owns_client and self._client is not None:
            await self._client.aclose()
            self._client = None
