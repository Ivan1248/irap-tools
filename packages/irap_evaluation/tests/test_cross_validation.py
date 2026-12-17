import dataclasses as dc

import numpy as np
import pytest

from irap_data.folds import add_fold_splits, make_folds
from irap_data.metadata import load_irap_metadata
from irap_evaluation.baselines import compute_class_prior, make_prior_predictions
from irap_evaluation.bootstrap import compare_methods, compute_bootstrap_intervals
from irap_evaluation.cross_validation import (
    group_bootstrap_by_road_group,
    join_fold_predictions,
)
from irap_evaluation.evaluation import evaluate_predictions
from irap_evaluation.evaluation_sets import get_full_set
from irap_evaluation.predictions import (
    PredictionFormatError,
    replace_header_fields,
    select_segments,
)

from synthetic_vietnam import DATASET, make_predictions, write_metadata_dir

NUM_FOLDS = 3


@pytest.fixture
def base_metadata(tmp_path):
    return load_irap_metadata(write_metadata_dir(tmp_path, num_training_roads=5))


@pytest.fixture
def folds(base_metadata):
    return make_folds(base_metadata, "cv3", NUM_FOLDS, None)


@pytest.fixture
def metadata(base_metadata, folds):
    return add_fold_splits(base_metadata, folds)


def _make_fold_predictions(metadata, folds, *, name="m", seed=0, reverse_classes=False):
    """Return predictions of every labeled segment, and their parts of the test split of each
    fold as predictions of the model of the fold."""
    whole = make_predictions(metadata.vocabulary, metadata.splits[folds.joined_test_split],
                             name=name, seed=seed, model_seed=0, reverse_classes=reverse_classes)

    def select_fold(k: int):
        split = folds.get_split_name(k, "test")
        part = select_segments(whole, metadata.splits[split])
        return dc.replace(part, header=replace_header_fields(
            part.header, split=split, training_splits=(folds.get_split_name(k, "train"),),
            early_stopping_splits=(folds.get_split_name(k, "val"),)))

    return whole, [select_fold(k) for k in range(folds.num_folds)]


def test_joined_predictions_score_like_those_of_one_model(metadata, folds):
    whole, parts = _make_fold_predictions(metadata, folds)
    joined = join_fold_predictions(reversed(parts), folds)
    evaluation_set = get_full_set(metadata, DATASET, folds.joined_test_split)
    whole = dc.replace(whole, header=dc.replace(whole.header, split=folds.joined_test_split))
    assert (evaluate_predictions(joined, evaluation_set).metrics
            == evaluate_predictions(whole, evaluation_set).metrics)
    model = joined.header.model
    assert model.get_split_use(joined.header.split) == "held_out"
    assert model.training_splits == ("cv3-0-train", "cv3-1-train", "cv3-2-train")
    assert (model.method_name, model.seed) == ("m", 0)


def test_models_trained_without_a_validation_split_are_joined(metadata, folds):
    _, parts = _make_fold_predictions(metadata, folds)
    parts = [dc.replace(p, header=replace_header_fields(
        p.header, training_splits=(folds.get_split_name(k, "trainval"),),
        early_stopping_splits=())) for k, p in enumerate(parts)]
    model = join_fold_predictions(parts, folds).header.model
    assert model.training_splits == ("cv3-0-trainval", "cv3-1-trainval", "cv3-2-trainval")
    assert model.get_split_use(folds.joined_test_split) == "held_out"


def test_classes_are_joined_by_code(metadata, folds):
    _, parts = _make_fold_predictions(metadata, folds)
    _, reversed_parts = _make_fold_predictions(metadata, folds, reverse_classes=True)
    joined = join_fold_predictions([parts[0], *reversed_parts[1:]], folds)
    for attr, codes in joined.attribute_to_irap_codes.items():
        num_first = len(parts[0].segment_ids)
        np.testing.assert_array_equal(
            joined.probs[attr][num_first:],
            np.concatenate([p.probs[attr][:, ::-1] for p in reversed_parts[1:]]))
        assert codes == parts[0].attribute_to_irap_codes[attr]


def test_every_fold_is_needed_once(metadata, folds):
    _, parts = _make_fold_predictions(metadata, folds)
    for wrong in (parts[:-1], [*parts, parts[0]], [parts[0], parts[0], parts[1]]):
        with pytest.raises(PredictionFormatError, match="once each"):
            join_fold_predictions(wrong, folds)


@pytest.mark.parametrize("values, message", [
    (dict(method_name="other"), "method name"), (dict(seed=1), "seed"),
    (dict(context_offsets=(0,)), "context offsets"),
    (dict(other_training_datasets=("iRAP-BH",)), "other training datasets"),
    (dict(training_splits=None), "unknown"),
    # Splits that can have segments of the test split of fold 2.
    (dict(training_splits=("cv3-1-train",)), "used"), (dict(training_splits=("train",)), "used"),
    (dict(early_stopping_splits=("cv3-2-test",)), "used")])
def test_models_that_do_not_belong_to_the_folds_are_refused(metadata, folds, values, message):
    _, parts = _make_fold_predictions(metadata, folds)
    parts[2] = dc.replace(parts[2], header=replace_header_fields(parts[2].header, **values))
    with pytest.raises(PredictionFormatError, match=message):
        join_fold_predictions(parts, folds)


def test_zero_shot_models_are_joined(metadata, folds):
    _, parts = _make_fold_predictions(metadata, folds)
    parts = [dc.replace(p, header=replace_header_fields(
        p.header, training_splits=(), early_stopping_splits=())) for p in parts]
    assert join_fold_predictions(parts, folds).header.model.training_splits == ()


def test_the_prior_of_each_fold_is_of_its_training_split(metadata, folds):
    def predict(k: int):
        prior = compute_class_prior(metadata, DATASET, 1.0, folds.get_split_name(k, "train"))
        split = folds.get_split_name(k, "test")
        num_labeled = prior.training_supports["Number of lanes"].sum()
        assert num_labeled == len(metadata.splits[folds.get_split_name(k, "train")])
        return make_prior_predictions(prior, split, get_full_set(metadata, DATASET,
                                                                 split).segment_ids)

    joined = join_fold_predictions([predict(k) for k in range(NUM_FOLDS)], folds)
    result = evaluate_predictions(joined, get_full_set(metadata, DATASET,
                                                       folds.joined_test_split))
    assert np.isfinite(result.metrics.aggregates["aNLL"])


def test_group_bootstrap_changes_only_the_resampled_units(metadata, folds):
    evaluation_set = get_full_set(metadata, DATASET, folds.joined_test_split)
    grouped_set = group_bootstrap_by_road_group(evaluation_set, folds)
    joined = [join_fold_predictions(_make_fold_predictions(metadata, folds, name=n, seed=s)[1],
                                    folds) for n, s in (("a", 0), ("b", 1))]
    by_block = [evaluate_predictions(p, evaluation_set, max_block_length_m=100.0) for p in joined]
    by_group = [evaluate_predictions(p, grouped_set) for p in joined]
    assert by_group[0].num_blocks == folds.num_groups < by_block[0].num_blocks
    # The sums over the units differ only in their rounding.
    assert by_group[0].metrics.aggregates == pytest.approx(by_block[0].metrics.aggregates)
    assert (compute_bootstrap_intervals(by_group[:1], num_resamples=50)
            != compute_bootstrap_intervals(by_block[:1], num_resamples=50))
    compare_methods(by_group[:1], by_group[1:], num_resamples=50)
    with pytest.raises(ValueError, match="different segments"):
        compare_methods(by_group[:1], by_block[1:], num_resamples=50)
    # Each road is a group and, with the default block length, one block, so the units are the same.
    by_road = evaluate_predictions(joined[0], evaluation_set)
    assert (compute_bootstrap_intervals(by_group[:1], num_resamples=50)
            == compute_bootstrap_intervals([by_road], num_resamples=50))
