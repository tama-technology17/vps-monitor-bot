"""Monitor & kontrol container Docker lewat Docker SDK (hanya nama di whitelist .env)."""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Sequence

import docker
from docker.errors import DockerException

from bot.utils.formatting import redact

ALLOWED_OPS = ("start", "stop", "restart")
_ISO_RE = re.compile(r"^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})")


class DockerUnavailable(RuntimeError):
    """Docker daemon/socket tidak bisa dihubungi atau SDK gagal."""


@dataclass(frozen=True)
class ContainerInfo:
    name: str
    id: str = ""
    image: str = ""
    state: str = "missing"
    status: str = "tidak ditemukan"
    uptime_seconds: int | None = None
    ports: str = ""

    @property
    def found(self) -> bool:
        return self.state != "missing"

    @property
    def is_running(self) -> bool:
        return self.state == "running"


@dataclass(frozen=True)
class ContainerStats:
    running: bool
    cpu_percent: float = 0.0
    mem_usage: int = 0
    mem_limit: int = 0
    mem_percent: float = 0.0


@dataclass(frozen=True)
class DockerImage:
    id: str
    tags: list[str] = field(default_factory=list)
    size: int = 0
    created: str = ""


@dataclass(frozen=True)
class DockerDisk:
    images_size: int = 0
    containers_size: int = 0
    volumes_size: int = 0
    build_cache_size: int = 0
    image_count: int = 0
    container_count: int = 0
    volume_count: int = 0

    @property
    def total(self) -> int:
        return self.images_size + self.containers_size + self.volumes_size + self.build_cache_size


def _client(host: str | None) -> docker.DockerClient:
    try:
        if host:
            return docker.DockerClient(base_url=host, timeout=20)
        return docker.from_env(timeout=20)
    except DockerException as exc:
        raise DockerUnavailable(redact(str(exc))[:300]) from exc


def _friendly_error(exc: Exception) -> str:
    text = redact(str(exc)).strip().replace("\n", " ")
    return text[:300] or type(exc).__name__


def _uptime_from_attrs(attrs: dict) -> int | None:
    state = attrs.get("State") or {}
    if state.get("Status") != "running":
        return None
    started = str(state.get("StartedAt") or "")
    match = _ISO_RE.match(started)
    if not match:
        return None
    try:
        started_dt = datetime.strptime(match.group(1), "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
    except ValueError:
        return None
    return max(0, int((datetime.now(timezone.utc) - started_dt).total_seconds()))


def _format_ports(attrs: dict) -> str:
    ports = (attrs.get("NetworkSettings") or {}).get("Ports") or {}
    items: list[str] = []
    for container_port, bindings in list(ports.items())[:4]:
        if bindings:
            host_port = bindings[0].get("HostPort") or ""
            items.append(f"{host_port}→{container_port}" if host_port else container_port)
        else:
            items.append(container_port)
    return ", ".join(items)


def _image_label(container: docker.models.containers.Container) -> str:
    try:
        tags = container.image.tags
    except Exception:
        tags = []
    if tags:
        return tags[0]
    return str((container.attrs.get("Config") or {}).get("Image") or container.attrs.get("Image") or "")


def _list_containers_sync(names: Sequence[str], host: str | None) -> list[ContainerInfo]:
    if not names:
        return []
    client = _client(host)
    try:
        found = {c.name: c for c in client.containers.list(all=True)}
    except DockerException as exc:
        raise DockerUnavailable(_friendly_error(exc)) from exc
    finally:
        client.close()

    result: list[ContainerInfo] = []
    for name in names:
        container = found.get(name)
        if container is None:
            result.append(ContainerInfo(name=name))
            continue
        attrs = container.attrs or {}
        state = str((attrs.get("State") or {}).get("Status") or container.status or "unknown")
        result.append(
            ContainerInfo(
                name=name,
                id=str(container.short_id or "")[:12],
                image=_image_label(container),
                state=state,
                status=str(container.status or state),
                uptime_seconds=_uptime_from_attrs(attrs),
                ports=_format_ports(attrs),
            )
        )
    return result


async def list_containers(names: Sequence[str], host: str | None = None) -> list[ContainerInfo]:
    return await asyncio.to_thread(_list_containers_sync, list(names), host)


def _stats_sync(name: str, host: str | None) -> ContainerStats:
    client = _client(host)
    try:
        container = client.containers.get(name)
        if container.status != "running":
            return ContainerStats(running=False)
        stats = container.stats(stream=False) or {}
    finally:
        client.close()

    cpu_stats = stats.get("cpu_stats") or {}
    pre_stats = stats.get("precpu_stats") or {}
    cpu_delta = float((cpu_stats.get("cpu_usage") or {}).get("total_usage") or 0) - float(
        (pre_stats.get("cpu_usage") or {}).get("total_usage") or 0
    )
    system_delta = float(cpu_stats.get("system_cpu_usage") or 0) - float(pre_stats.get("system_cpu_usage") or 0)
    online = cpu_stats.get("online_cpus") or len((cpu_stats.get("cpu_usage") or {}).get("percpu_usage") or [])
    online = int(online or 1)
    cpu_percent = (cpu_delta / system_delta) * online * 100.0 if cpu_delta > 0 and system_delta > 0 else 0.0

    mem_stats = stats.get("memory_stats") or {}
    usage = int(mem_stats.get("usage") or 0)
    detail = mem_stats.get("stats") or {}
    cache = int(detail.get("total_inactive_file") or detail.get("inactive_file") or detail.get("cache") or 0)
    usage = max(0, usage - cache)
    limit = int(mem_stats.get("limit") or 0)
    mem_percent = (usage / limit * 100.0) if limit > 0 else 0.0
    return ContainerStats(
        running=True,
        cpu_percent=round(max(0.0, cpu_percent), 2),
        mem_usage=usage,
        mem_limit=limit,
        mem_percent=round(mem_percent, 2),
    )


async def get_container_stats(name: str, host: str | None = None) -> ContainerStats:
    try:
        return await asyncio.to_thread(_stats_sync, name, host)
    except DockerUnavailable:
        raise
    except DockerException as exc:
        raise DockerUnavailable(_friendly_error(exc)) from exc


def _logs_sync(name: str, tail: int, host: str | None) -> str:
    client = _client(host)
    try:
        container = client.containers.get(name)
        out, err = container.logs(tail=tail, timestamps=False, stdout=True, stderr=True, demux=True)
    except DockerException as exc:
        raise DockerUnavailable(_friendly_error(exc)) from exc
    finally:
        client.close()
    parts: list[str] = []
    if out:
        parts.append(out.decode("utf-8", "replace") if isinstance(out, (bytes, bytearray)) else str(out))
    if err:
        err_text = err.decode("utf-8", "replace") if isinstance(err, (bytes, bytearray)) else str(err)
        if err_text.strip():
            parts.append(err_text)
    return redact("\n".join(p for p in parts if p).strip())


async def get_container_logs(name: str, tail: int = 30, host: str | None = None) -> str:
    return await asyncio.to_thread(_logs_sync, name, max(1, min(int(tail), 300)), host)


def _list_images_sync(host: str | None, limit: int) -> list[DockerImage]:
    client = _client(host)
    try:
        images = client.images.list()
    except DockerException as exc:
        raise DockerUnavailable(_friendly_error(exc)) from exc
    finally:
        client.close()
    result = [
        DockerImage(
            id=str(img.short_id or "").replace("sha256:", "")[:12],
            tags=list(img.tags or []),
            size=int(img.attrs.get("Size") or 0),
            created=str(img.attrs.get("Created") or "")[:19],
        )
        for img in images
    ]
    result.sort(key=lambda i: i.size, reverse=True)
    return result[:limit]


async def list_images(host: str | None = None, limit: int = 20) -> list[DockerImage]:
    return await asyncio.to_thread(_list_images_sync, host, limit)


def _df_sync(host: str | None) -> DockerDisk:
    client = _client(host)
    try:
        df = client.df()
    except DockerException as exc:
        raise DockerUnavailable(_friendly_error(exc)) from exc
    finally:
        client.close()
    images = df.get("Images") or []
    containers = df.get("Containers") or []
    volumes = df.get("Volumes") or []
    build_cache = df.get("BuildCache") or []
    layers_size = int(df.get("LayersSize") or 0)
    images_size = layers_size or sum(int(img.get("Size") or 0) for img in images)
    return DockerDisk(
        images_size=images_size,
        containers_size=sum(int(c.get("SizeRw") or 0) for c in containers),
        volumes_size=sum(int((v.get("UsageData") or {}).get("Size") or 0) for v in volumes),
        build_cache_size=sum(int(b.get("Size") or 0) for b in build_cache),
        image_count=len(images),
        container_count=len(containers),
        volume_count=len(volumes),
    )


async def docker_disk_usage(host: str | None = None) -> DockerDisk:
    return await asyncio.to_thread(_df_sync, host)


def _control_sync(name: str, op: str, host: str | None) -> tuple[bool, str]:
    if op not in ALLOWED_OPS:
        return False, f"Operasi tidak diizinkan: {op}"
    client = _client(host)
    try:
        container = client.containers.get(name)
        if op == "start":
            container.start()
        elif op == "stop":
            container.stop(timeout=15)
        else:
            container.restart(timeout=15)
        try:
            container.reload()
            state = container.status
        except Exception:
            state = "unknown"
        return True, f"Container {name} {op} selesai (status sekarang: {state})"
    except DockerException as exc:
        return False, _friendly_error(exc)
    finally:
        client.close()


async def control_container(name: str, op: str, host: str | None = None) -> tuple[bool, str]:
    try:
        return await asyncio.to_thread(_control_sync, name, op, host)
    except DockerUnavailable as exc:
        return False, str(exc)
