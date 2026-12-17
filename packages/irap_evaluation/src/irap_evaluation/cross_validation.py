"""Scoring of the models of cross-validation folds (`irap_data.CrossValidationFolds`) as one model.

`join_fold_predictions` joins the predictions of the test splits of all folds, which are then
scored on the evaluation sets of the split `CrossValidationFolds.joined_test_split`, like the
predictions of any model. `group_bootstrap_by_road_group` makes the bootstrap resample the road
groups of the folds.

`docs/evaluation.md#cross-validation` gives the reasons.
"""

import dataclasses as dc
import typing as T

import numpy as np

from irap_data.folds import FOLD_SPLIT_TO_ROLES, CrossValidationFolds

from .ensembling import make_composite_model_info
from .evaluation_sets import EvaluationSet
from .methods import get_model_field_name
from .predictions import (
    ModelInfo,
    PredictionFormatError,
    PredictionHeader,
    Predictions,
    align_classes,
    get_header_field,
)
from .sequence_blocks import make_group_placement

#: The fields of a header and its model that are the same for all folds: those that identify the
#: model, except its splits, which are those of the fold.
_SHARED_HEADER_FIELDS = tuple(
    f.name for cls in (PredictionHeader, ModelInfo) for f in dc.fields(cls)
    if f.compare and f.name not in ("split", "model", "training_splits", "early_stopping_splits"))


def join_fold_predictions(fold_predictions: T.Iterable[Predictions],
                          folds: CrossValidationFolds) -> Predictions:
    """Join the predictions of the test splits of all folds, each by the model of its fold.

    The split of the joined predictions is `folds.joined_test_split`. Their model has the method
    name and seed that the models of the folds share, and uses every split that one of them uses
    (`ensembling.make_composite_model_info`). As no model is trained on the test split of its own
    fold, the joined test split is held out (`ModelInfo.get_split_use`).

    Args:
        fold_predictions: Predictions of the test split of each fold
            (`CrossValidationFolds.get_split_name`), in any order.

    Raises:
        PredictionFormatError: If the predictions are not of the test splits of all folds, once
            each, they differ in dataset, method, seed, context offsets, output kind or iRAP
            codes, or a model used other splits than those of its fold without the test split, or
            its training splits are unknown.
    """
    split_to_fold = {folds.get_split_name(k, "test"): k for k in range(folds.num_folds)}
    fold_predictions = list(fold_predictions)
    splits = sorted(p.header.split for p in fold_predictions)
    if splits != sorted(split_to_fold):
        raise PredictionFormatError(f"The predictions must be of the splits"
                                    f" {list(split_to_fold)}, once each, got {splits}.")
    fold_predictions.sort(key=lambda p: split_to_fold[p.header.split])
    _check_folds_agree(fold_predictions)
    for fold_index, predictions in enumerate(fold_predictions):
        _check_uses_only_splits_of_fold(predictions.header, folds, fold_index)
    first = fold_predictions[0]
    aligned = [align_classes(p, first.attribute_to_irap_codes) for p in fold_predictions]
    model = first.header.model
    return Predictions(
        header=dc.replace(
            first.header, split=folds.joined_test_split,
            model=make_composite_model_info(
                [p.header.model for p in fold_predictions], model.method_name,
                method_display_name=model.method_display_name, seed=model.seed,
                details={"fold_models": [p.header.model.to_json_dict()
                                         for p in fold_predictions]})),
        output_kind=first.output_kind, attribute_to_irap_codes=first.attribute_to_irap_codes,
        segment_ids=tuple(s for p in aligned for s in p.segment_ids),
        probs={a: np.concatenate([p.probs[a] for p in aligned]) for a in first.attributes})


def _check_folds_agree(fold_predictions: T.Sequence[Predictions]) -> None:
    """Check that the predictions of the folds are those of one method and seed."""
    def get_shared_fields(predictions: Predictions) -> dict[str, T.Any]:
        return {**{get_model_field_name(f): get_header_field(predictions.header, f)
                   for f in _SHARED_HEADER_FIELDS},
                "output kind": predictions.output_kind,
                "attributes": frozenset(predictions.attributes)}

    first_fields = get_shared_fields(fold_predictions[0])
    for predictions in fold_predictions[1:]:
        fields = get_shared_fields(predictions)
        if differing := [name for name, value in fields.items() if value != first_fields[name]]:
            raise PredictionFormatError(
                f"The predictions of {fold_predictions[0].header.split} and"
                f" {predictions.header.split} differ in their {', '.join(differing)}.")


def _check_uses_only_splits_of_fold(header: PredictionHeader, folds: CrossValidationFolds,
                                    fold_index: int) -> None:
    """Check that the model was trained and selected only on the splits of the fold other than its
    test split. Any other split can have segments of the test split of the fold."""
    model = header.model
    if model.training_splits is None:
        raise PredictionFormatError(f"The training splits of the model {model.label!r} of"
                                    f" {header.split} are unknown.")
    allowed = {folds.get_split_name(fold_index, s) for s in FOLD_SPLIT_TO_ROLES if s != "test"}
    if other := sorted({*model.training_splits, *model.early_stopping_splits} - allowed):
        raise PredictionFormatError(f"The model {model.label!r} of {header.split} used {other},"
                                    f" which can have segments of {header.split}. The splits of"
                                    f" its fold are {sorted(allowed)}.")


def group_bootstrap_by_road_group(evaluation_set: EvaluationSet,
                                  folds: CrossValidationFolds) -> EvaluationSet:
    """Return the evaluation set with the road groups of the folds as the units that the bootstrap
    resamples, instead of the sequence blocks.

    The scores are the same. The intervals of results on the two sets differ, and
    `methods.check_results_are_comparable` refuses to compare such results.

    Raises:
        KeyError: If a road of the evaluation set has no group.
    """
    groups = tuple(f"group{folds.road_id_to_group[road_id]}"
                   for road_id in evaluation_set.segment_placement.sequence_ids)
    return dc.replace(evaluation_set, segment_placement=make_group_placement(groups))
