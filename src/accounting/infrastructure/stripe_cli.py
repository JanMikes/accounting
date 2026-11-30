"""Stripe financial reports through the official Stripe CLI (docs/decisions/0009).

The app never touches a Stripe key: every call goes through `stripe … --live`, which uses the
CLI's own login (`stripe login`, valid 90 days). Only stdout is parsed — the CLI writes its
banner to stderr. Report files are downloaded from files.stripe.com via ``--api-base`` (works,
but undocumented — kept in this one adapter).
"""

from __future__ import annotations

import json
import subprocess
import time
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from typing import Any

from accounting.application.ports import ReportRequest, ReportResult
from accounting.domain.errors import ValidationError

FILES_API_BASE = "https://files.stripe.com/"
Runner = Callable[[list[str]], "subprocess.CompletedProcess[bytes]"]


def _run(args: list[str]) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(args, capture_output=True, check=False, timeout=120)


class StripeCliReports:
    platform = "stripe"

    def __init__(
        self,
        binary: str = "stripe",
        runner: Runner = _run,
        poll_interval: float = 3.0,
        timeout: float = 900.0,
        workers: int = 6,
    ) -> None:
        self._binary = binary
        self._runner = runner
        self._poll_interval = poll_interval
        self._timeout = timeout
        self._workers = workers

    # ── plumbing ──────────────────────────────────────────────────────
    def _call(self, *args: str) -> bytes:
        try:
            done = self._runner([self._binary, *args, "--live"])
        except FileNotFoundError as exc:
            raise ValidationError(
                "The Stripe CLI is not installed (brew install stripe/stripe-cli/stripe)."
            ) from exc
        if done.returncode != 0:
            tail = done.stderr.decode("utf-8", "replace").strip().splitlines()[-1:] or ["?"]
            raise ValidationError(f"stripe {args[0]} {args[1]} failed: {tail[0][:200]}")
        return done.stdout

    def _json(self, *args: str) -> dict[str, Any]:
        raw = self._call(*args).decode("utf-8", "replace")
        start = raw.find("{")
        try:
            data = json.loads(raw[start:]) if start >= 0 else None
        except json.JSONDecodeError:
            data = None
        if not isinstance(data, dict):
            raise ValidationError(f"stripe {args[0]} {args[1]}: unexpected output")
        if data.get("error") and "object" not in data:  # API error (objects carry `error: null`)
            error = data["error"] if isinstance(data["error"], dict) else {}
            message = str(error.get("message") or error)[:200]
            if "expired" in message.lower() or "api key" in message.lower():
                message += " — run `stripe login`"
            raise ValidationError(f"Stripe: {message}")
        return data

    # ── PlatformReports ───────────────────────────────────────────────
    def account_id(self) -> str:
        account = self._json("get", "/v1/account").get("id")
        if not isinstance(account, str) or not account.startswith("acct_"):
            raise ValidationError("Stripe did not report an account id")
        return account

    def data_available(self, report_type: str) -> tuple[datetime, datetime]:
        data = self._json("get", f"/v1/reporting/report_types/{report_type}")
        return (
            datetime.fromtimestamp(int(data["data_available_start"]), UTC),
            datetime.fromtimestamp(int(data["data_available_end"]), UTC),
        )

    def _create(self, request: ReportRequest) -> str:
        args = ["post", "/v1/reporting/report_runs", "-d", f"report_type={request.report_type}"]
        for key, value in request.parameters:
            args += ["-d", f"parameters[{key}]={value}"]
        run_id = self._json(*args).get("id")
        if not isinstance(run_id, str):
            raise ValidationError(f"Stripe did not create a {request.report_type} report run")
        return run_id

    def _download(self, file_id: str, size: int) -> bytes:
        content = self._call("get", f"/v1/files/{file_id}/contents", "--api-base", FILES_API_BASE)
        if len(content) == size + 1 and content.endswith(b"\n"):
            content = content[:-1]  # the CLI appends a newline when printing
        if len(content) != size:
            raise ValidationError(
                f"Download of {file_id} incomplete: {len(content)} ≠ {size} bytes"
            )
        return content

    def _finish(self, request: ReportRequest, run_id: str) -> ReportResult:
        deadline = time.monotonic() + self._timeout
        while True:
            run = self._json("get", f"/v1/reporting/report_runs/{run_id}")
            status = run.get("status")
            if status == "succeeded":
                result = run.get("result") or {}
                content = self._download(str(result["id"]), int(result["size"]))
                return ReportResult(request=request, run_id=run_id, content=content)
            if status == "failed":
                return ReportResult(
                    request, run_id, b"", error=str(run.get("error") or "failed")[:200]
                )
            if time.monotonic() > deadline:
                raise ValidationError(f"Stripe report {run_id} did not finish in time")
            time.sleep(self._poll_interval)

    def _try_create(self, request: ReportRequest) -> str | ValidationError:
        try:
            return self._create(request)
        except ValidationError as exc:
            return exc

    def _try_finish(self, request: ReportRequest, run_id: str | ValidationError) -> ReportResult:
        if isinstance(run_id, ValidationError):
            return ReportResult(request, "", b"", error=str(run_id))
        try:
            return self._finish(request, run_id)
        except ValidationError as exc:
            return ReportResult(request, run_id, b"", error=str(exc))

    def run(self, requests: Sequence[ReportRequest]) -> list[ReportResult]:
        """Create all report runs first, then wait for and download them, concurrently.
        A report that cannot be produced comes back with ``error`` set."""
        with ThreadPoolExecutor(max_workers=self._workers) as pool:
            run_ids = list(pool.map(self._try_create, requests))
            return list(pool.map(self._try_finish, requests, run_ids))
