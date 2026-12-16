"""Real Terraform provisioning for every provider that declares a TerraformLayout (GCP, Azure).

Provider specifics come only through the adapter ports: provisioning_credentials (env vars
for the Terraform provider), ensure_state_backend, and render_terraform. AWS keeps its own
path in terraform_worker. Gated by settings.REAL_PROVISIONING_PROVIDERS and never run
against a real account yet: see infra/gcp/README.md and infra/azure/README.md.

Unlike the AWS path, a permanent failure does not auto-destroy: an untested provider leaves
what it created in place and says so, rather than running an equally untested destroy.
"""
import fcntl
import json
import logging
import os
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

from api.cloud_providers.adapters.base import ProvisioningUnavailable
from api.models.database import Database
from api.models.environment import Environment
from api.services import provisioning_messages as msg
from api.services.log_redaction import redact_provisioning_text
from django.db import transaction

logger = logging.getLogger(__name__)

APPLY = ["terraform", "apply", "-auto-approve", "-no-color", "-input=false"]
OUTPUT = ["terraform", "output", "-json"]
DESTROY = ["terraform", "destroy", "-auto-approve", "-no-color", "-input=false"]
STATE_LIST = ["terraform", "state", "list"]
LIVE_FOR_DESTROY = ["PENDING", "PROVISIONING", "ACTIVE", "ERROR", "DELETING"]


class UnprotectStep:
    def __init__(self, modules):
        self.modules = list(modules)

    def targets(self, state_addresses) -> list:
        """Exact addresses of managed resources already in the state: their dependencies exist too,
        so the targeted apply changes only Terraform's protection flag and creates nothing."""
        prefixes = tuple(f"{module}." for module in self.modules)
        return sorted({a for a in state_addresses if a.startswith(prefixes) and ".data." not in f".{a}"})

    def run(self, work_dir, env, logs):
        listed = subprocess.run(STATE_LIST, cwd=work_dir, capture_output=True, text=True, env=env, check=False)
        targets = self.targets(listed.stdout.split()) if listed.returncode == 0 else []
        if not targets:
            # No state yet (state list fails) or no protected instance in it: nothing to switch off.
            logs.append(f"[UNPROTECT] no protected database in the state\n{listed.stderr}".rstrip())
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        cmd = [*APPLY, "-refresh=false", *(f"-target={t}" for t in targets)]
        step = subprocess.run(cmd, cwd=work_dir, capture_output=True, text=True, env=env, check=False)
        logs.append(f"[UNPROTECT {' '.join(targets)}]\n{step.stdout}\n{step.stderr}")
        return step


class LayoutProvisioner:
    def __init__(self, adapter):
        self.adapter = adapter

    def provision(self, infra, retry_count: int = 0) -> None:
        from api.services.terraform_config import _LIVE_DB_STATUSES_FOR_CONFIG

        if not self.adapter.provisions_for_real(infra.compute_type):
            self._refuse(infra)
            return
        env = self._mark(infra, retry_count)
        try:
            credentials = self.adapter.provisioning_credentials(infra)
            self.adapter.ensure_state_backend(infra, credentials)
            databases = list(Database.objects.filter(environment_id=env.id, status__in=_LIVE_DB_STATUSES_FOR_CONFIG))
            config = self.adapter.render_terraform(infra, databases)
        except (ProvisioningUnavailable, ValueError) as e:
            self._fail(env, str(e), "")
            return

        result = self._run(infra, config, credentials, [APPLY, OUTPUT])
        if not result["success"]:
            if result["transient"] and self._retry(infra, retry_count, result):
                return
            self._fail(env, result["error"], result["logs"])
            return

        from api.services.terraform_worker import TerraformWorker

        outputs = {key: entry.get("value") for key, entry in json.loads(result["output"]).items()}
        TerraformWorker._save_outputs(
            str(infra.id), {"logs": result["logs"]}, tf_vars={}, credentials={}, region=infra.region,
            account_id=infra.code, compute_type=infra.compute_type, prefetched_outputs=outputs,
        )

    def destroy(self, infra) -> None:
        if not self.adapter.provisions_for_real(infra.compute_type):
            self._refuse(infra)
            return
        env = Environment.objects.get(infrastructure_id=infra.id)
        try:
            credentials = self.adapter.provisioning_credentials(infra)
            databases = list(Database.objects.filter(environment_id=env.id, status__in=LIVE_FOR_DESTROY))
            config = self.adapter.render_terraform(infra, databases, teardown=True)
        except (ProvisioningUnavailable, ValueError) as e:
            self._destroy_failed(env, str(e), "")
            return
        result = self._run(infra, config, credentials, [*self._unprotect(infra, databases), DESTROY])
        if not result["success"]:
            self._destroy_failed(env, result["error"], result["logs"])
            return
        with transaction.atomic():
            Database.objects.filter(environment=env).exclude(status="DELETED").update(
                status="DELETED", host=None, port=None,
            )
            Environment.objects.filter(id=env.id).update(status="DESTROYED", logs=result["logs"], error_message=None)

    def _unprotect(self, infra, databases) -> list:
        """Deletion protection is checked against the state, so a destroy first applies the teardown
        rendering (protection off) to each protected database that is in the state. Only those: a
        targeted apply of one that was never created would create it."""
        from api.cloud_providers.terraform_layout import protected_addresses

        modules = protected_addresses(self.adapter.layout_for(infra.compute_type), databases)
        return [UnprotectStep(modules)] if modules else []

    def _refuse(self, infra) -> None:
        logger.error("Refusing real Terraform for %s infrastructure %s: provider not in REAL_PROVISIONING_PROVIDERS",
                     self.adapter.provider_id, infra.id)
        Environment.objects.filter(infrastructure_id=infra.id).update(
            status="ERROR", error_message=msg.real_provisioning_off(self.adapter.label),
        )

    @staticmethod
    def _mark(infra, retry_count):
        with transaction.atomic():
            env = Environment.objects.select_for_update().get(infrastructure_id=infra.id)
            env.status = "UPDATING" if env.first_activated_at is not None else "PROVISIONING"
            env.retry_count = retry_count
            env.save(update_fields=["status", "retry_count"])
        return env

    @staticmethod
    def _retry(infra, retry_count, result) -> bool:
        from api.services.infra_queue import InfraQueue
        from api.services.terraform_worker import (
            MAX_RETRIES,
            _capped_error,
            _capped_logs,
        )

        if retry_count >= MAX_RETRIES:
            return False
        Environment.objects.filter(infrastructure_id=infra.id).update(
            logs=_capped_logs(result["logs"]),
            error_message=_capped_error(f"Retry {retry_count + 1}: {result['error']}"),
        )
        InfraQueue.release_lock(str(infra.id))
        InfraQueue.enqueue_provision(str(infra.id), retry_count=retry_count + 1)
        return True

    def _fail(self, env, error, logs) -> None:
        from api.services.terraform_worker import _capped_error, _capped_logs

        message = _capped_error(error, msg.not_rolled_back(self.adapter.label))
        with transaction.atomic():
            if env.first_activated_at is not None:
                Environment.objects.filter(id=env.id).update(
                    status="ACTIVE", logs=_capped_logs(env.logs, "\n[FAILED UPDATE]\n", logs),
                    error_message=_capped_error(f"Update failed: {error}"),
                )
                Database.objects.filter(
                    environment=env, status__in=["PENDING", "PROVISIONING", "DELETING"],
                ).update(status="ERROR", error_message=_capped_error(f"Update failed: {error}"))
            else:
                Environment.objects.filter(id=env.id).update(
                    status="ERROR", logs=_capped_logs(logs), error_message=message,
                )

    def _destroy_failed(self, env, error, logs) -> None:
        from api.services.terraform_worker import _capped_error, _capped_logs

        Environment.objects.filter(id=env.id).update(
            status="ERROR", logs=_capped_logs(logs),
            error_message=_capped_error(f"Destroy failed: {error}", msg.may_remain(self.adapter.label)),
        )

    def _run(self, infra, config, credentials, commands) -> dict:
        try:
            with self.adapter.terraform_session(infra, credentials) as session_credentials:
                return self._run_in_session(infra, config, session_credentials, commands)
        except ProvisioningUnavailable as e:
            return self._result(False, [f"[ERROR] {e!s}"], [], error=str(e))

    def _run_in_session(self, infra, config, credentials, commands) -> dict:
        from api.services.terraform_worker import TerraformWorker

        secrets = [v for k, v in credentials.items() if v and k not in self.adapter.non_secret_env]
        work_dir = Path(f"/dev/shm/tf-{infra.id}")
        plugin_cache_dir = TerraformWorker._plugin_cache_dir()
        logs = []
        try:
            work_dir.mkdir(parents=True, exist_ok=True)
            (work_dir / "main.tf").write_text(config)
            shutil.copytree(self.adapter.layout_for(infra.compute_type).modules_dir / "modules", work_dir / "modules",
                            dirs_exist_ok=True, ignore=shutil.ignore_patterns(".terraform", ".terraform.lock.hcl"))
            env = {
                "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
                "HOME": os.environ.get("HOME", "/tmp"),
                "TF_IN_AUTOMATION": "1",
                "TF_INPUT": "0",
                "TF_PLUGIN_CACHE_DIR": str(plugin_cache_dir),
                "TF_PLUGIN_CACHE_MAY_BREAK_DEPENDENCY_LOCK_FILE": "true",
                **credentials,
            }
            with open(plugin_cache_dir / ".init.lock", "w") as init_lock:
                fcntl.flock(init_lock, fcntl.LOCK_EX)
                step = subprocess.run(["terraform", "init", "-no-color", "-input=false"], cwd=work_dir,
                                      capture_output=True, text=True, env=env, check=False)
            logs.append(f"[INIT]\n{step.stdout}\n{step.stderr}")
            for cmd in commands:
                if step.returncode != 0:
                    break
                if isinstance(cmd, UnprotectStep):
                    step = cmd.run(work_dir, env, logs)
                    continue
                step = subprocess.run(cmd, cwd=work_dir, capture_output=True, text=True, env=env, check=False)
                if cmd is not OUTPUT:
                    logs.append(f"[COMMAND]\n{step.stdout}\n{step.stderr}")
            if step.returncode != 0:
                return self._result(False, logs, secrets, error=step.stderr)
            return self._result(True, logs, secrets, output=step.stdout)
        except Exception as e:
            logs.append(f"[ERROR] Terraform execution failed: {e!s}")
            return self._result(False, logs, secrets, error=f"Terraform execution failed: {e!s}")
        finally:
            shutil.rmtree(work_dir, ignore_errors=True)

    @staticmethod
    def _result(success, logs, secrets, *, error=None, output=None) -> dict:
        from api.services.terraform_support import TerraformSupportMixin

        result = {
            "success": success,
            "transient": TerraformSupportMixin._is_transient_error(error or ""),
            "logs": redact_provisioning_text("\n".join(logs), secrets=secrets).text,
            "error": redact_provisioning_text(error or "", secrets=secrets).text,
        }
        if output is not None:
            result["output"] = output
        return result
