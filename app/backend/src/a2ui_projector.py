from __future__ import annotations

import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from a2ui.catalog_transformers import ComponentPruningTransformer
from a2ui.core import Catalog
from a2ui.core.basic_catalog import BasicCatalog
from a2ui.inference_formats.direct_json import DirectJsonFormatFactory
from a2ui.parser import A2uiPart, ErrorPart, TextPart
from a2ui.processor import A2uiGenerator, CatalogConfig

CATALOG_ID = "https://syncore.local/catalogs/workbench/v1/catalog.json"


def message_to_dict(message) -> dict:
    return message.model_dump(by_alias=True, exclude_none=True)


def catalog_path() -> Path:
    return Path(__file__).resolve().parents[3] / "packages" / "contracts" / "a2ui" / "workbench-catalog.json"


def table_message(surface_id: str = "run-metrics") -> dict[str, Any]:
    return {
        "version": "1.0",
        "createSurface": {
            "surfaceId": surface_id,
            "catalogId": BasicCatalog("1.0").catalog_id,
            "components": [
                {
                    "id": "root",
                    "component": "Card",
                    "child": "layout",
                },
                {
                    "id": "layout",
                    "component": "Column",
                    "children": ["title", "metrics"],
                },
                {
                    "id": "title",
                    "component": "Text",
                    "text": "本次运行指标",
                },
                {
                    "id": "metrics",
                    "component": "WorkbenchTable",
                    "@catalogId": CATALOG_ID,
                    "caption": "Run telemetry",
                    "columns": ["阶段", "状态", "耗时"],
                    "rows": [
                        ["接收请求", "完成", "12 ms"],
                        ["模型推理", "完成", "0.8 s"],
                        ["界面投影", "完成", "24 ms"],
                    ],
                },
            ],
        },
    }


class A2UIStreamProjector:
    def __init__(self) -> None:
        basic = BasicCatalog("1.0")
        custom = Catalog.from_json(json.loads(catalog_path().read_text(encoding="utf-8")))
        self.catalog_ids = [basic.catalog_id, CATALOG_ID]
        self.generator = A2uiGenerator(
            catalogs=[
                CatalogConfig(
                    basic,
                    transformers=[ComponentPruningTransformer(["Card", "Column", "Row", "Text", "Button"])],
                ),
                CatalogConfig(custom),
            ],
            inference_format_factory=DirectJsonFormatFactory(),
        )

    @property
    def prompt_snippet(self) -> str:
        processor = self.generator.create_processor({"1.0": {"supportedCatalogIds": self.catalog_ids}})
        return processor.prompt_snippet

    def parse_response(self, content: str) -> tuple[list[dict], str]:
        processor = self.generator.create_processor({"1.0": {"supportedCatalogIds": self.catalog_ids}})
        parts = processor.parse_response(content)
        messages: list[dict] = []
        text: list[str] = []
        for part in parts:
            if isinstance(part, TextPart):
                text.append(part.text)
            elif isinstance(part, A2uiPart):
                messages.extend(message_to_dict(message) for message in part.a2ui)
        return messages, "".join(text)

    async def project(self, chunks: AsyncIterator[str]):
        processor = self.generator.create_processor({"1.0": {"supportedCatalogIds": self.catalog_ids}})
        stream = processor.open_stream(after_rejected_block="continue")
        async for chunk in chunks:
            for part in stream.feed(chunk):
                yield part
        for part in stream.close():
            yield part


def part_payload(part: A2uiPart | ErrorPart | TextPart) -> dict[str, Any]:
    if isinstance(part, TextPart):
        return {"kind": "text", "text": part.text}
    if isinstance(part, ErrorPart):
        return {"kind": "error", "message": str(part.error)}
    return {"kind": "a2ui", "messages": [message_to_dict(message) for message in part.a2ui]}
