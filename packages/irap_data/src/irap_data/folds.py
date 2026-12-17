"""Cross-validation folds of the labeled roads of a dataset.

Each fold k has its own splits, whose names contain the name of the folds and k, e.g.
`geo10-3-train`, `geo10-3-val` and `geo10-3-test` (`CrossValidationFolds.get_split_name`). So a
split name stands for the same segments everywhere, and the splits of `splits.json` are unchanged.
The test splits of all folds together are the split `geo10-test`
(`CrossValidationFolds.joined_test_split`), which has every labeled segment once.

The folds are made of groups of roads (`group_roads_by_distance`), so that roads close to each
other, e.g. two directions of one road, are in the same fold.
"""

import dataclasses as dc
import functools
import json
import math
import typing as T
from pathlib import Path

import numpy as np

from .metadata import (
    IRAPMetadata,
    get_split_group,
    group_segments_by_road,
    is_unlabeled_split,
)

_EARTH_RADIUS_M = 6_371_000.0

#: The use of the segments of a fold: the test split of fold k has its roads, the validation split
#: those of the next fold, and the training split those of the other folds.
FoldRole = T.Literal["train", "val", "test"]

#: The splits of a fold: one for each role, and 'trainval', the training split for training without
#: a validation split.
FoldSplit = T.Literal["train", "val", "trainval", "test"]
#: The roles of the segments of each split of a fold.
FOLD_SPLIT_TO_ROLES: T.Mapping[FoldSplit, tuple[FoldRole, ...]] = {
    "train": ("train",), "val": ("val",), "trainval": ("train", "val"), "test": ("test",)}


@dc.dataclass(frozen=True)
class CrossValidationFolds:
    """An assignment of the labeled roads of a dataset to groups, and of the groups to folds.

    Attributes:
        name: The prefix of the names of the splits of the folds, e.g. 'geo10'.
        max_linking_distance_m: The maximum distance of the roads that `group_roads_by_distance`
            linked, or None if each road is a group.
        road_id_to_group: The group of each labeled road.
        group_to_fold: The fold of each group.

    Raises:
        ValueError: If the name is blank, the groups are not 0, 1, ... with a fold each, the folds
            are not 0, 1, ..., or there are fewer than 3, one for each role.
    """

    name: str
    max_linking_distance_m: float | None
    road_id_to_group: T.Mapping[str, int]
    group_to_fold: tuple[int, ...]

    def __post_init__(self):
        object.__setattr__(self, "group_to_fold", tuple(self.group_to_fold))
        if not self.name.strip():
            raise ValueError("The name of the folds must not be blank.")
        if set(self.road_id_to_group.values()) != set(range(self.num_groups)):
            raise ValueError(f"The roads are not in the groups 0 to {self.num_groups - 1}"
                             f" of the folds {self.name!r}.")
        if set(self.group_to_fold) != set(range(self.num_folds)) or self.num_folds < 3:
            raise ValueError(f"The folds {self.name!r} must be 0, 1, ..., at least 3, got"
                             f" {sorted(set(self.group_to_fold))}.")

    @functools.cached_property
    def num_folds(self) -> int:
        return len(set(self.group_to_fold))

    @property
    def num_groups(self) -> int:
        return len(self.group_to_fold)

    @property
    def joined_test_split(self) -> str:
        """The name of the split with the test segments of all folds."""
        return f"{self.name}-test"

    def get_split_name(self, fold_index: int, fold_split: FoldSplit) -> str:
        """Return the name of a split of a fold (see `FoldSplit`), e.g. 'geo10-3-train'.

        Raises:
            ValueError: If there is no such fold or split.
        """
        self._check_fold_index(fold_index)
        if fold_split not in FOLD_SPLIT_TO_ROLES:
            raise ValueError(f"The split of a fold must be one of {tuple(FOLD_SPLIT_TO_ROLES)}, got"
                             f" {fold_split!r}.")
        return f"{self.name}-{fold_index}-{fold_split}"

    def get_dataset_key_to_split(self, fold_index: int, has_val_split: bool) -> dict[str, str]:
        """Return the splits of a fold by the names that they have in a dataset without folds, e.g.
        'train' -> 'geo10-3-train' and 'unlabeled_train' -> 'unlabeled_geo10-3-train'.

        Args:
            has_val_split: If False, 'train' is the split 'trainval' of the fold, and there is no
                'val'.
        """
        key_to_fold_split: dict[str, FoldSplit] = (
            {"train": "train", "val": "val", "test": "test"} if has_val_split else
            {"train": "trainval", "test": "test"})
        return {
            key: split for labeled_key, fold_split in key_to_fold_split.items()
            for key, split in zip(get_split_group(labeled_key),
                                  get_split_group(self.get_split_name(fold_index, fold_split)))}

    def get_role(self, road_id: str, fold_index: int) -> FoldRole:
        """Return the role of the segments of a labeled road in a fold (see `FoldRole`)."""
        self._check_fold_index(fold_index)
        offset = (self.group_to_fold[self.road_id_to_group[road_id]] - fold_index) % self.num_folds
        return "test" if offset == 0 else "val" if offset == 1 else "train"

    def _check_fold_index(self, fold_index: int) -> None:
        if fold_index not in range(self.num_folds):
            raise ValueError(f"The fold index of the folds {self.name!r} must be from 0 to"
                             f" {self.num_folds - 1}, got {fold_index!r}.")


# Files ############################################################################################

def load_folds(path: str | Path) -> CrossValidationFolds:
    """Load the folds that `write_folds` wrote. Their name is the stem of the file name."""
    path = Path(path)
    return CrossValidationFolds(name=path.stem,
                                **json.loads(path.read_text(encoding="utf-8")))


def write_folds(folds: CrossValidationFolds, output_dir: str | Path) -> Path:
    """Write the folds to `<output_dir>/<name>.json` and return the path."""
    path = Path(output_dir) / f"{folds.name}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    content = dc.asdict(folds)
    del content["name"]
    # The same line ends on every platform, so that the same folds give the same file.
    path.write_text(json.dumps(content, indent=1) + "\n", encoding="utf-8", newline="\n")
    return path


# Making folds #####################################################################################

def make_folds(metadata: IRAPMetadata, name: str, num_folds: int,
               max_linking_distance_m: float | None) -> CrossValidationFolds:
    """Make folds of the labeled roads of a dataset: group the roads with
    `group_roads_by_distance`, and assign the groups to folds of similar numbers of labeled
    segments with `assign_groups_to_folds`.

    Args:
        max_linking_distance_m: See `group_roads_by_distance`.

    Raises:
        ValueError: If a labeled segment is in no road sequence, there are fewer groups than
            folds, or see `CrossValidationFolds`.
    """
    road_id_to_segment_ids = _get_labeled_road_segment_ids(metadata)
    coordinates = metadata.segment_coordinates
    road_id_to_group = group_roads_by_distance(
        {road_id: np.array([coordinates[s] for s in segment_ids])
         for road_id, segment_ids in road_id_to_segment_ids.items()}, max_linking_distance_m)
    group_sizes = [0] * len(set(road_id_to_group.values()))
    for road_id, group in road_id_to_group.items():
        group_sizes[group] += len(road_id_to_segment_ids[road_id])
    return CrossValidationFolds(name, max_linking_distance_m, road_id_to_group,
                                assign_groups_to_folds(group_sizes, num_folds))


def group_roads_by_distance(road_id_to_coordinates: T.Mapping[str, np.ndarray],
                            max_linking_distance_m: float | None) -> dict[str, int]:
    """Group roads by single linkage: two roads with segments at most `max_linking_distance_m`
    apart are in one group, and so are roads that other roads link. So the roads of different
    groups are more than `max_linking_distance_m` apart.

    Args:
        road_id_to_coordinates: The (latitude, longitude) of the segments of each road in degrees,
            shape (N, 2) with N > 0.
        max_linking_distance_m: None for no links, i.e. a group per road.

    Returns:
        Road ID -> group index. The groups are numbered in the order of their first road ID, so
        they do not depend on the order of the roads.
    """
    road_ids = sorted(road_id_to_coordinates)
    if max_linking_distance_m is None:
        return {road_id: i for i, road_id in enumerate(road_ids)}
    road_points = [_to_unit_vectors(road_id_to_coordinates[r]) for r in road_ids]
    points = np.concatenate(road_points)
    road_starts = np.cumsum([0, *(len(p) for p in road_points[:-1])])
    # The dot product of unit vectors is the cosine of the angle between them.
    min_cosine = math.cos(max_linking_distance_m / _EARTH_RADIUS_M)

    first_roads = np.arange(len(road_ids))  # the first road of the group of each road
    for road, points_of_road in enumerate(road_points):
        is_close = (points_of_road @ points.T >= min_cosine).any(0)  # (number of points,)
        is_linked = np.logical_or.reduceat(is_close, road_starts)
        is_linked[road] = True  # also if the cosine of a segment with itself is rounded below 1
        linked_first_roads = first_roads[is_linked]
        first_roads[np.isin(first_roads, linked_first_roads)] = linked_first_roads.min()
    _, groups = np.unique(first_roads, return_inverse=True)
    return dict(zip(road_ids, groups.tolist()))


def _to_unit_vectors(coordinates: np.ndarray) -> np.ndarray:
    """Convert (N, 2) latitudes and longitudes in degrees to (N, 3) unit vectors."""
    latitude, longitude = np.radians(np.asarray(coordinates, dtype=np.float64)).T
    return np.stack([np.cos(latitude) * np.cos(longitude), np.cos(latitude) * np.sin(longitude),
                     np.sin(latitude)], axis=1)


def assign_groups_to_folds(group_sizes: T.Sequence[int], num_folds: int) -> tuple[int, ...]:
    """Assign groups to folds of similar total sizes: from the largest group to the smallest, each
    to the fold with the smallest total so far. The first group or fold is taken on ties.

    Returns:
        The fold of each group.

    Raises:
        ValueError: If there are fewer groups than folds.
    """
    if len(group_sizes) < num_folds:
        raise ValueError(f"{len(group_sizes)} groups cannot fill {num_folds} folds.")
    fold_sizes = [0] * num_folds
    group_to_fold = [0] * len(group_sizes)
    for group in sorted(range(len(group_sizes)), key=lambda g: -group_sizes[g]):
        fold = fold_sizes.index(min(fold_sizes))
        group_to_fold[group] = fold
        fold_sizes[fold] += group_sizes[group]
    return tuple(group_to_fold)


# Splits ###########################################################################################

def _group_by_road(metadata: IRAPMetadata, segment_ids: T.Sequence[str]) -> dict[str, list[str]]:
    return group_segments_by_road(segment_ids,
                                  [metadata.sequence_index[sid][0] for sid in segment_ids])


def _get_labeled_road_segment_ids(metadata: IRAPMetadata) -> dict[str, list[str]]:
    """Return the segments of the labeled splits by road (`IRAPMetadata.sequence_index`).

    Raises:
        ValueError: If a segment is in no road sequence.
    """
    labeled_segment_ids: list[str] = []
    for split, segment_ids in metadata.splits.items():
        if is_unlabeled_split(split):
            continue
        if without_road := [s for s in segment_ids if s not in metadata.sequence_index]:
            raise ValueError(f"{len(without_road)} segments of the split {split!r} are in no road"
                             f" sequence, e.g. {without_road[:3]}, so they have no fold.")
        labeled_segment_ids.extend(segment_ids)
    return _group_by_road(metadata, labeled_segment_ids)


def add_fold_splits(metadata: IRAPMetadata, folds: CrossValidationFolds) -> IRAPMetadata:
    """Return the metadata with the splits of the folds added to its splits:
    - the splits of each fold (`CrossValidationFolds.get_split_name`), with the segments of the
      labeled splits,
    - their unlabeled splits (`metadata.get_split_group`), with the segments of the unlabeled
      splits that are in the sequence of a labeled road, without the splits that would be empty.
      The other unlabeled segments are in no fold.
    - `CrossValidationFolds.joined_test_split`, with all segments of the labeled splits.

    Raises:
        ValueError: If the roads of the folds are not the labeled roads of the metadata, e.g. for
            folds of another build, a labeled segment is in no road sequence, or the metadata
            has a split of the same name.
    """
    road_id_to_segment_ids = _get_labeled_road_segment_ids(metadata)
    if differing := folds.road_id_to_group.keys() ^ road_id_to_segment_ids.keys():
        raise ValueError(f"The folds {folds.name!r} are of other roads than the labeled ones of"
                         f" {metadata.metadata_dir}: {len(differing)} differ, e.g."
                         f" {sorted(differing)[:3]}.")
    road_id_to_unlabeled_segment_ids = _group_by_road(metadata, [
        sid for split, segment_ids in metadata.splits.items() if is_unlabeled_split(split)
        for sid in segment_ids if sid in metadata.sequence_index])

    fold_splits: dict[str, list[str]] = {}
    for fold_index in range(folds.num_folds):
        for fold_split, roles in FOLD_SPLIT_TO_ROLES.items():
            road_ids = [r for r in road_id_to_segment_ids if folds.get_role(r, fold_index) in roles]
            split, unlabeled_split = get_split_group(folds.get_split_name(fold_index, fold_split))
            fold_splits[split] = [sid for r in road_ids for sid in road_id_to_segment_ids[r]]
            if unlabeled_segment_ids := [sid for r in road_ids
                                         for sid in road_id_to_unlabeled_segment_ids.get(r, ())]:
                fold_splits[unlabeled_split] = unlabeled_segment_ids
    fold_splits[folds.joined_test_split] = [
        sid for segment_ids in road_id_to_segment_ids.values() for sid in segment_ids]
    if existing := fold_splits.keys() & metadata.splits.keys():
        raise ValueError(f"The metadata already has the splits {sorted(existing)}.")
    return dc.replace(metadata, splits={**metadata.splits, **fold_splits})
