from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import TypedDict

from sqlalchemy.ext.asyncio import AsyncSession

from lib.agent.agent_provider_catalog import CUSTOM_SENTINEL_ID
from lib.backends.generation_type_buckets import custom_model_buckets
from lib.catalog.lifecycle import entry_lifecycle
from lib.config.repository import SystemSettingRepository
from lib.config.service import ConfigService
from lib.config.tts import patch_global_tts
from lib.custom_provider.endpoints import EndpointSpec
from lib.custom_provider.model_facts import model_entry
from lib.db.models.custom_provider import CustomProvider, CustomProviderModel
from lib.db.repositories.agent_credential_repo import AgentCredentialRepository


class PackageAgentModels(TypedDict):
    model: str
    haiku_model: str
    sonnet_model: str
    opus_model: str
    subagent_model: str


async def apply_package_defaults(
    session: AsyncSession,
    provider: CustomProvider,
    models: Iterable[CustomProviderModel],
    specs: Mapping[str, EndpointSpec],
    narration_voice: str | None,
) -> None:
    selected: dict[str, str] = {}
    for row in sorted(models, key=lambda model: not model.is_default):
        spec = specs[row.endpoint]
        if (
            not row.is_enabled
            or entry_lifecycle(model_entry(row.model_id, spec.media_type, row.entry_binding)).discontinued
        ):
            continue
        pair = f"{provider.provider_id}/{row.model_id}"
        if spec.media_type in ("text", "audio"):
            selected.setdefault(f"default_{spec.media_type}_backend", pair)
            continue
        for bucket in sorted(
            custom_model_buckets(
                endpoint=row.endpoint,
                model_id=row.model_id,
                capability_overrides=row.capability_overrides,
                endpoint_spec=spec,
                entry_binding=row.entry_binding,
            )
        ):
            selected.setdefault(f"default_{spec.media_type}_backend_{bucket}", pair)

    settings = SystemSettingRepository(session)
    audio = selected.pop("default_audio_backend", None)
    if audio is not None:
        await settings.lock_audio_group()
        if not await settings.get("default_audio_backend"):
            patch = {"default_audio_backend": audio}
            if narration_voice:
                patch["narration_voice"] = narration_voice
            await patch_global_tts(ConfigService(session), session, patch)
    saved = await settings.get_all()
    for key, pair in selected.items():
        legacy_key = key.rsplit("_", 1)[0] if key.endswith(("_t2i", "_i2i", "_i2v", "_r2v")) else key
        if not saved.get(legacy_key):
            await settings.set_if_blank(key, pair)


async def apply_package_agent(
    session: AsyncSession,
    provider: CustomProvider,
    model: str,
    messages_base_url: str,
) -> None:
    settings = SystemSettingRepository(session)
    binding = f"provider_package_agent_credential:{provider.id}"
    repo = AgentCredentialRepository(session)
    linked_id = await settings.get(binding)
    linked = await repo.get(int(linked_id)) if linked_id.isdecimal() else None
    fields = PackageAgentModels(
        model=model, haiku_model=model, sonnet_model=model, opus_model=model, subagent_model=model
    )
    active = await repo.get_active()
    if linked is not None and linked.base_url == messages_base_url and linked.preset_id == CUSTOM_SENTINEL_ID:
        credential = await repo.update(linked.id, api_key=provider.api_key, **fields)
    else:
        credential = await repo.create(
            preset_id=CUSTOM_SENTINEL_ID,
            display_name=provider.display_name,
            base_url=messages_base_url,
            api_key=provider.api_key,
            **fields,
        )
        await settings.upsert(binding, str(credential.id))
    if active is None and credential is not None:
        await repo.set_active(credential.id)
