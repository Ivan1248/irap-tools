"""Metadata directories of synthetic roads with one attribute, 'A', for the tests."""

import json
import typing as T
from pathlib import Path

from irap_data.metadata import MetaFiles


def write_road_metadata_dir(path: Path, road_to_segment_ids: T.Mapping[str, list[str]],
                            splits: T.Mapping[str, list[str]],
                            segment_id_to_road_data: T.Mapping[str, dict]) -> Path:
    """Write the metadata files of roads whose segments all have an image path. The codes of the
    classes of 'A' are 1 and 2."""
    files = {
        MetaFiles.ATTRIBUTE_METADATA: {
            "attribute_to_idx": {"A": 0},
            "attribute_value_to_irap_number": {"A": {"a1": 1, "a2": 2}}},
        MetaFiles.SEGMENT_ID_TO_DATA_PATHS: {
            s: {"rgb": f"images/{s}.png"} for ids in road_to_segment_ids.values() for s in ids},
        MetaFiles.SEGMENT_ID_TO_ROAD_DATA: segment_id_to_road_data,
        MetaFiles.ROAD_ID_TO_SEGMENT_ID_SEQUENCE: road_to_segment_ids,
        MetaFiles.SPLITS: splits}
    path.mkdir(parents=True, exist_ok=True)
    for name, content in files.items():
        (path / name).write_text(json.dumps(content), encoding="utf-8")
    return path
