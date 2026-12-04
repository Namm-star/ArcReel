"""Build an ArcReel model package from CanvasProAI's published machine catalogue."""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from pathlib import Path

from lib.custom_provider.endpoints import ENDPOINT_REGISTRY
from server.routers.custom_providers import ProviderModelPackage

DEFAULT_PACKAGE = Path("frontend/public/canvaspro-models-full.v1.json")
SAMPLE_PACKAGE = DEFAULT_PACKAGE.with_name("canvaspro-models.v1.json")
IMAGE_ENDPOINTS = {
    "aistars-image": "canvaspro-aistars-image",
    "gpt-image-sync": "canvaspro-sync-image",
    "hc-expanded-image": "canvaspro-hc-expanded-image",
    "hc-image": "canvaspro-hc-image",
    "hc-token-image": "canvaspro-hc-token-image",
    "kr-gemini": "canvaspro-kr-gemini-image",
    "kr-gpt-image-25-26": "canvaspro-kr-gpt-image",
    "kr-image": "canvaspro-kr-image",
    "suanli-sunburst-openai-image": "canvaspro-sync-image",
}
TEXT_ENDPOINTS = (
    ("/v1/responses", "openai-responses"),
    ("/v1/messages", "anthropic-messages"),
    ("/v1/chat/completions", "openai-chat"),
)
GUIDE_JSON = re.compile(r"^```json[ \t]*\n(.*?)^```[ \t]*$", re.MULTILINE | re.DOTALL)


def read_catalogue(path: Path) -> dict:
    source = path.read_text(encoding="utf-8-sig")
    if source.lstrip().startswith("{"):
        return json.loads(source)
    for match in reversed(list(GUIDE_JSON.finditer(source))):
        block = match[1]
        if all(f'"{key}"' in block for key in ("document_version", "counts", "models", "profiles")):
            return json.loads(block)
    raise ValueError("CanvasProAI's machine catalogue is missing from the guide")


def choose_text_endpoint(profile: dict) -> str:
    paths = set(re.findall(r'"/v1/(?:responses|messages|chat/completions)"', json.dumps(profile)))
    if not paths and "required_responses" in profile:
        paths.add('"/v1/responses"')
    for path, endpoint in TEXT_ENDPOINTS:
        if json.dumps(path) in paths:
            return endpoint
    raise ValueError("No supported text protocol in this profile")


def image_config(row: dict) -> dict:
    profile = row["profile"]
    endpoint = "canvaspro-sync-image" if profile.startswith("image-sync-gpt-image-") else IMAGE_ENDPOINTS[profile]
    config = {"endpoint": endpoint, "resolution": (row.get("resolutions") or ["1K"])[0]}
    if profile == "aistars-image":
        config["capability_overrides"] = {"max_reference_images": row["media"]["images"]}
    return config


def suanli_video_config(row: dict) -> dict:
    compatible = [
        variant
        for variant in row["variants"]
        if {"none", "images", "audios+images"} & set(variant["referenceCombinations"])
    ]
    variants = compatible or row["variants"]
    durations: dict[str, set[int]] = {}
    for variant in variants:
        durations.setdefault(variant["resolution"], set()).update(variant["seconds"])
    images = [
        variant["maxReferences"]["images"] for variant in compatible if "images" in variant["referenceCombinations"]
    ]
    audios = [
        variant["maxReferences"]["audios"] if "audios+images" in variant["referenceCombinations"] else 0
        for variant in compatible
    ]
    return video_config(
        "canvaspro-suanli-video",
        list(durations),
        sorted(set().union(*durations.values())),
        text=any("none" in variant["referenceCombinations"] for variant in compatible),
        images=min(images, default=0),
        audios=min(audios, default=0),
        by_resolution={resolution: sorted(seconds) for resolution, seconds in durations.items()},
        is_enabled=bool(compatible),
    )


def video_config(
    endpoint: str,
    resolutions: list[str],
    durations: list[int],
    *,
    text: bool = True,
    first: bool = False,
    last: bool = False,
    images: int = 0,
    audios: int = 0,
    by_resolution: dict[str, list[int]] | None = None,
    is_enabled: bool = True,
) -> dict:
    caps = {
        "text_to_video": text,
        "first_frame": first,
        "last_frame": last,
        "max_reference_images": images,
        "reference_audio_mode": "direct" if audios else "none",
        "max_reference_audio_count": audios,
        "durations": sorted({seconds for seconds in durations if seconds > 0}),
        "resolutions": resolutions,
    }
    if by_resolution and len(by_resolution) > 1:
        caps["duration_constraints"] = {"by_resolution": by_resolution}
    editable = ENDPOINT_REGISTRY[endpoint].video_description("").editable
    return {
        "endpoint": endpoint,
        "resolution": "720p" if "720p" in resolutions else resolutions[0],
        "is_enabled": is_enabled,
        "capability_overrides": {key: value for key, value in caps.items() if key in editable},
    }


def model_config(row: dict, profiles: dict) -> dict:
    kind = row.get("kind") or row["category"]
    profile = row["profile"]
    if kind == "text":
        return {"endpoint": choose_text_endpoint(profiles[profile])}
    if kind == "image":
        return image_config(row)
    if profile == "suanli-video":
        return suanli_video_config(row)
    if profile == "aistars-video":
        modes = set(row["modes"])
        endpoint = "canvaspro-aistars-video-frames" if "first-frame-to-video" in modes else "canvaspro-aistars-video"
        return video_config(
            endpoint,
            row["resolutions"],
            row["durations"],
            text="text2video" in modes,
            first=bool({"first-frame-to-video", "frames2video"} & modes),
            last="frames2video" in modes,
            images=row["media"]["images"] if "image2video" in modes else 0,
            audios=row["media"]["audios"] if "image2video" in modes else 0,
        )
    if profile == "hc-video":
        return video_config(
            "canvaspro-hccn-video",
            row["resolutions"],
            row["durations"],
            first=True,
            last=True,
            images=row["media"]["images"],
            audios=row["media"]["audios"],
        )
    if profile == "longtaitou-video":
        variants = row["variants"]
        modes = {variant["mode"] for variant in variants}
        return video_config(
            "canvaspro-longtaitou-video",
            row["resolutions"],
            row["durations"],
            first="first-frame" in modes,
            last="first-last" in modes,
            images=max(variant["media"]["images"] for variant in variants),
            audios=max(
                (
                    variant["media"]["audios"]
                    for variant in variants
                    if "images+audios" in variant["reference_combinations"]
                ),
                default=0,
            ),
        )
    raise ValueError(f"Unsupported public catalogue profile: {profile}")


def build_package(catalogue: dict) -> tuple[dict, Counter]:
    seed = json.loads(SAMPLE_PACKAGE.read_text(encoding="utf-8"))
    defaults = {row["model_id"]: row for row in seed["models"]}
    counts = Counter()
    models = []
    ids = set()
    for source in catalogue["models"]:
        model_id = source["model"]
        if model_id in ids:
            raise ValueError(f"Duplicate model ID: {model_id}")
        ids.add(model_id)
        config = model_config(source, catalogue["profiles"])
        kind = source.get("kind") or source["category"]
        if ENDPOINT_REGISTRY[config["endpoint"]].media_type != kind:
            raise ValueError(f"Wrong media type for {model_id}: {config['endpoint']}")
        current = defaults.get(model_id, {})
        row = {"model_id": model_id, "display_name": current.get("display_name", model_id), **config}
        if current:
            row["is_default"] = True
            if kind == "text":
                row["capability_overrides"] = current["capability_overrides"]
        counts[kind] += 1
        models.append(row)
    if dict(counts) != {kind: catalogue["counts"][kind] for kind in ("text", "image", "video")}:
        raise ValueError(f"Catalogue counts do not match its published summary: {counts}")
    if sum(counts.values()) != catalogue["counts"]["total"]:
        raise ValueError("Catalogue total does not match")
    package = {**seed, "base_url": catalogue["base_url"], "models": models}
    if package["agent_model"] not in ids:
        package.pop("agent_model")
    ProviderModelPackage.model_validate(package)
    return package, counts


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("catalogue", type=Path, help="CanvasProAI model guide Markdown or its embedded JSON")
    parser.add_argument("--output", type=Path, default=DEFAULT_PACKAGE)
    args = parser.parse_args()
    catalogue = read_catalogue(args.catalogue)
    package, counts = build_package(catalogue)
    with args.output.open("w", encoding="utf-8", newline="\n") as output:
        json.dump(package, output, ensure_ascii=False, indent=2)
        output.write("\n")
    disabled = [row["model_id"] for row in package["models"] if not row.get("is_enabled", True)]
    print(f"{catalogue['document_version']}: {dict(counts)}, enabled={len(package['models']) - len(disabled)}")
    for model_id in disabled:
        print(f"Requires a video reference: {model_id}")


if __name__ == "__main__":
    main()
