"""Tests of the cross-validation folds (`irap_data.folds`) and of the datasets of a fold."""

import collections
import json
from pathlib import Path

import numpy as np
import pytest

from irap_data.context_window import ContextWindow
from irap_data.folds import (
    CrossValidationFolds,
    add_fold_splits,
    assign_groups_to_folds,
    group_roads_by_distance,
    load_folds,
    make_folds,
    write_folds,
)
from irap_data.metadata import MetaFiles, is_unlabeled_split, load_irap_metadata

from synthetic_roads import write_road_metadata_dir

ROLES = ("train", "val", "test")
#: The labeled roads: their split, number of segments and latitude in degrees. A degree of latitude
#: is about 111 km, so the roads 'a', 'b' and 'c' are 2.2 km from each other in a chain.
ROADS = {"a": ("train", 4, 10.00), "b": ("val", 3, 10.02), "c": ("train", 2, 10.04),
         "d": ("train", 5, 11.0), "e": ("train", 6, 12.0), "f": ("test", 4, 13.0),
         "g": ("train", 1, 14.0)}
NUM_UNLABELED = 2  # per labeled road, after its labeled segments


def _get_road(segment_id: str) -> str:
    return segment_id.split("_")[0]


def write_metadata_dir(path: Path) -> Path:
    """Write the labeled roads of `ROADS`, each with `NUM_UNLABELED` unlabeled segments, and the
    road 'u' without labels."""
    road_to_labeled = {r: [f"{r}_{i}" for i in range(n)] for r, (_, n, _) in ROADS.items()}
    road_to_unlabeled = {**{r: [f"{r}_u{i}" for i in range(NUM_UNLABELED)] for r in ROADS},
                         "u": ["u_u0", "u_u1"]}
    splits = {"train": [], "val": [], "test": [], "unlabeled_train": list(road_to_unlabeled["u"])}
    for road, (split, _, _) in ROADS.items():
        splits[split] += road_to_labeled[road]
        splits.setdefault(f"unlabeled_{split}", []).extend(road_to_unlabeled[road])
    return write_road_metadata_dir(
        path,
        {r: road_to_labeled.get(r, []) + unlabeled for r, unlabeled in road_to_unlabeled.items()},
        splits,
        {s: {"section": road, "distance_km": 0.02 * i, "length_km": 0.02,
             "lat": ROADS[road][2], "lon": 105 + 1e-4 * i, "required_attributes": {"A": 1}}
         for road, segments in road_to_labeled.items() for i, s in enumerate(segments)})


@pytest.fixture
def metadata(tmp_path):
    return load_irap_metadata(write_metadata_dir(tmp_path / "META"))


# Making folds #####################################################################################

def _get_partition(road_to_group) -> set[frozenset[str]]:
    group_to_roads = collections.defaultdict(set)
    for road, group in road_to_group.items():
        group_to_roads[group].add(road)
    return {frozenset(roads) for roads in group_to_roads.values()}


def test_roads_are_grouped_also_through_other_roads():
    coordinates = {r: np.array([[latitude, 105.0]]) for r, (_, _, latitude) in ROADS.items()}
    others = {frozenset(r) for r in "defg"}
    groups = group_roads_by_distance(coordinates, 2500.0)
    assert _get_partition(groups) == {frozenset("abc")} | others  # 'a' and 'c' are 4.4 km apart.
    assert _get_partition(group_roads_by_distance(coordinates, 2000.0)) == {
        frozenset(r) for r in ROADS}
    assert group_roads_by_distance(dict(reversed(coordinates.items())), 2500.0) == groups


def test_the_distance_of_roads_is_that_of_their_nearest_segments():
    # 1e-3 degrees of longitude at the equator are 111.2 m.
    roads = {"a": np.array([[0, 0], [0, 5e-3]]), "b": np.array([[0, 9e-3], [0, 6e-3]])}
    assert group_roads_by_distance(roads, 112.0) == {"a": 0, "b": 0}
    assert group_roads_by_distance(roads, 110.0) == {"a": 0, "b": 1}


def test_without_a_distance_each_road_is_a_group():
    same_place = np.array([[10.0, 105.0]])
    assert group_roads_by_distance({"b": same_place, "a": same_place}, None) == {"a": 0, "b": 1}


def test_groups_are_assigned_to_the_smallest_fold_from_the_largest_group():
    assert assign_groups_to_folds([1, 5, 4, 3, 3], 3) == (1, 0, 1, 2, 2)
    with pytest.raises(ValueError, match="cannot fill"):
        assign_groups_to_folds([1, 2], 3)


def test_folds_are_written_and_loaded(metadata, tmp_path):
    folds = make_folds(metadata, "geo3", 3, 2500.0)
    assert folds.road_id_to_group.keys() == ROADS.keys()
    assert (folds.num_folds, folds.num_groups) == (3, 5)
    path = write_folds(folds, tmp_path / "folds")
    assert path.name == "geo3.json"
    assert load_folds(path) == folds


@pytest.mark.parametrize("road_to_group, group_to_fold, message", [
    ({"a": 0, "b": 1, "c": 3}, (0, 1, 2), "groups"), ({"a": 0, "b": 1}, (0, 1), "at least 3"),
    ({"a": 0, "b": 1, "c": 2}, (0, 1, 3), "must be 0, 1")])
def test_invalid_folds_are_refused(road_to_group, group_to_fold, message):
    with pytest.raises(ValueError, match=message):
        CrossValidationFolds("f", None, road_to_group, group_to_fold)


# Splits ###########################################################################################

def test_the_splits_of_a_fold_share_no_group_and_have_every_labeled_segment(metadata):
    folds = make_folds(metadata, "geo3", 3, 2500.0)
    splits = add_fold_splits(metadata, folds).splits
    labeled = {s for split in ("train", "val", "test") for s in metadata.splits[split]}
    for k in range(folds.num_folds):
        role_to_segments = {role: splits[folds.get_split_name(k, role)] for role in ROLES}
        assert sorted(s for ids in role_to_segments.values() for s in ids) == sorted(labeled)
        role_to_groups = {role: {folds.road_id_to_group[_get_road(s)] for s in ids}
                          for role, ids in role_to_segments.items()}
        assert sum(map(len, role_to_groups.values())) == folds.num_groups
        assert all(role_to_groups.values())
        # The unlabeled segments follow their road, and a road without labels is in no fold.
        for role, segments in role_to_segments.items():
            unlabeled = splits[f"unlabeled_{folds.get_split_name(k, role)}"]
            assert {_get_road(s) for s in unlabeled} == {_get_road(s) for s in segments}
        assert role_to_segments["val"] == splits[
            folds.get_split_name((k + 1) % folds.num_folds, "test")]
        for prefix in ("", "unlabeled_"):
            train, val, trainval = (splits[prefix + folds.get_split_name(k, s)]
                                    for s in ("train", "val", "trainval"))
            assert sorted(trainval) == sorted(train + val)


def test_the_test_splits_of_the_folds_have_every_labeled_segment_once(metadata):
    folds = make_folds(metadata, "geo3", 3, 2500.0)
    splits = add_fold_splits(metadata, folds).splits
    tested = [s for k in range(3) for s in splits[folds.get_split_name(k, "test")]]
    assert len(tested) == len(set(tested)) == sum(n for _, n, _ in ROADS.values())
    assert sorted(splits["geo3-test"]) == sorted(tested)


def test_the_splits_of_the_dataset_are_unchanged(metadata):
    with_folds = add_fold_splits(metadata, make_folds(metadata, "geo3", 3, None))
    assert {s: with_folds.splits[s] for s in metadata.splits} == metadata.splits
    with pytest.raises(ValueError, match="already has"):
        add_fold_splits(with_folds, make_folds(metadata, "geo3", 3, None))


def test_folds_of_other_roads_are_refused(metadata):
    folds = make_folds(metadata, "geo3", 3, None)
    road_to_group = {("x" if r == "a" else r): g for r, g in folds.road_id_to_group.items()}
    with pytest.raises(ValueError, match="other roads"):
        add_fold_splits(metadata, CrossValidationFolds("geo3", None, road_to_group,
                                                       folds.group_to_fold))


def test_a_release_without_unlabeled_segments_has_no_unlabeled_fold_splits(tmp_path):
    path = write_metadata_dir(tmp_path)
    splits = json.loads((path / MetaFiles.SPLITS).read_text(encoding="utf-8"))
    (path / MetaFiles.SPLITS).write_text(json.dumps(
        {s: ids for s, ids in splits.items() if not is_unlabeled_split(s)}), encoding="utf-8")
    metadata = load_irap_metadata(path)
    with_folds = add_fold_splits(metadata, make_folds(metadata, "geo3", 3, None))
    assert not any(map(is_unlabeled_split, with_folds.splits))


# Datasets #########################################################################################

def _make_data(tmp_path: Path, **kwargs):
    pytest.importorskip("torch")
    pytest.importorskip("cv2")
    from irap_data import make_irap_data

    return make_irap_data(dataset_dir=tmp_path, metadata_dir=tmp_path / "META",
                          context_window=ContextWindow.required((0, -1)), **kwargs)


def test_the_datasets_of_a_fold_have_the_usual_keys_and_the_split_names_of_the_fold(metadata,
                                                                                    tmp_path):
    folds = make_folds(metadata, "geo3", 3, 2500.0)
    path = write_folds(folds, tmp_path)
    data = _make_data(tmp_path, folds_path=path, fold_index=1)
    assert set(data) == {p + role for role in ROLES for p in ("", "unlabeled_")}
    splits = add_fold_splits(metadata, folds).splits
    for role in ROLES:
        split = folds.get_split_name(1, role)
        assert data[role].info["split"] == split
        # The first segment of a road has no previous frame.
        assert data[role].segment_ids == [s for s in splits[split] if not s.endswith("_0")]
        for sid, context_ids in data[role].segment_id_to_context_ids.items():
            assert {_get_road(s) for s in context_ids} == {_get_road(sid)}


def test_a_fold_without_a_validation_split_trains_on_its_roads(metadata, tmp_path):
    path = write_folds(make_folds(metadata, "geo3", 3, 2500.0), tmp_path)
    with_val = _make_data(tmp_path, folds_path=path, fold_index=1)
    data = _make_data(tmp_path, folds_path=path, fold_index=1, fold_has_val_split=False)
    assert set(data) == {"train", "unlabeled_train", "test", "unlabeled_test"}
    assert data["train"].info["split"] == "geo3-1-trainval"
    assert sorted(data["train"].segment_ids) == sorted(
        with_val["train"].segment_ids + with_val["val"].segment_ids)
    assert data["test"].segment_ids == with_val["test"].segment_ids


def test_a_training_subset_of_a_fold_is_of_its_training_split(metadata, tmp_path):
    path = write_folds(make_folds(metadata, "geo3", 3, None), tmp_path)
    kwargs = dict(folds_path=path, fold_index=0)
    whole = _make_data(tmp_path, **kwargs)
    subset = _make_data(tmp_path, **kwargs, train_subset_unit="segment", train_subset_seed=0,
                        train_subset_fraction=0.5)
    assert set(subset["train"].segment_ids) < set(whole["train"].segment_ids)
    assert subset["val"].segment_ids == whole["val"].segment_ids


@pytest.mark.parametrize("kwargs, message", [
    (dict(fold_index=0), "A fold needs"), (dict(folds_path="f.json"), "A fold needs"),
    (dict(fold_has_val_split=False), "needs a fold")])
def test_incomplete_fold_arguments_are_refused(metadata, tmp_path, kwargs, message):
    with pytest.raises(ValueError, match=message):
        _make_data(tmp_path, **kwargs)


def test_an_unknown_fold_is_refused(metadata):
    folds = make_folds(metadata, "geo3", 3, None)
    for fold_index in (-1, 3):
        with pytest.raises(ValueError, match="from 0 to 2"):
            folds.get_split_name(fold_index, "test")
