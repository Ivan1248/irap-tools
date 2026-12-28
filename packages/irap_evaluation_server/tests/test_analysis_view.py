import dataclasses as dc
import functools
import urllib.parse

import irap_evaluation as ie
import pytest
from run_helpers import OTHER_SPLIT, add_model, make_model, score_and_get_models
from synthetic_vietnam import DATASET, SPLIT

from irap_evaluation_server.components.analysis_view import AnalysisView, resolve_view
from irap_evaluation_server.components.attribute_filter import AttributeSubset
from irap_evaluation_server.method_scores import get_model_evaluation_set
from irap_evaluation_server.view_defaults import ViewDefaults


@pytest.fixture
def models(archive, dataset_contexts, worker):
    """Add two models and score them on the reference set."""
    added = [add_model(archive, dataset_contexts, make_model(dataset_contexts, name))
             for name in ("a", "b")]
    return score_and_get_models(worker, [s.id for s in added])


def _resolve(view, models, dataset_contexts, attributes=()):
    subset = AttributeSubset.from_query(attributes, models[0].scores.attributes)
    return resolve_view(view, models, subset,
                        functools.partial(get_model_evaluation_set, dataset_contexts[DATASET]))


@pytest.mark.parametrize("panel", ["classes", "label_errors"])
def test_path_and_query_round_trip(dataset_contexts, panel):
    view = AnalysisView(DATASET, SPLIT, ie.MODEL_COMPATIBLE_SET_NAME, model_id=3,
                        compare_id=4, attribute_name="Lane width", cell=(1, 3),
                        segment_id="0004", panel=panel, class_sort="-f1",
                        is_all_models_disagreement_required=False,
                        is_reviewed_label_hidden=False)
    path = view.to_path(["Lane width", "Curvature"])
    query = urllib.parse.parse_qs(urllib.parse.urlparse(path).query)
    assert query["attribute"] == ["Lane width", "Curvature"]
    parse = functools.partial(AnalysisView.from_query, dataset_contexts=dataset_contexts,
                              defaults=ViewDefaults(), includes_private_splits=False)
    assert parse({k: v[0] for k, v in query.items()}) == view
    missed_view = dc.replace(view, cell=(1, None))
    query = urllib.parse.parse_qs(urllib.parse.urlparse(missed_view.to_path()).query)
    assert parse({k: v[0] for k, v in query.items()}) == missed_view
    default_view = AnalysisView(DATASET, SPLIT, ie.FULL_SET_NAME)
    assert parse({}) == default_view
    # The set is named also if it is the default, which admins can change.
    assert default_view.to_path() == f"/analysis?dataset={DATASET}&split={SPLIT}&set=full"
    for query, message in [({"split": "x"}, "not a labeled split"),
                           ({"set": "x"}, "Unknown evaluation set"),
                           ({"model": "x"}, "model number"), ({"cell": "1"}, "two indices"),
                           ({"cell": "1,x"}, "two indices"),
                           ({"panel": "x"}, "Unknown panel"),
                           ({"disagree": "x"}, "'disagree' is 'any'"),
                           ({"reviewed": "x"}, "'reviewed' is 'shown'")]:
        with pytest.raises(ValueError, match=message):
            parse(query)


def test_private_split_is_only_for_admins(two_split_contexts):
    """Only an account that can see the private splits analyses them, also as the default."""
    defaults = ViewDefaults(split=OTHER_SPLIT, evaluation_set=ie.REFERENCE_SET_NAME)
    parse = functools.partial(AnalysisView.from_query, dataset_contexts=two_split_contexts)
    assert parse({}, defaults=defaults, includes_private_splits=False) == AnalysisView(
        DATASET, SPLIT, ie.REFERENCE_SET_NAME)
    assert parse({}, defaults=defaults, includes_private_splits=True) == AnalysisView(
        DATASET, OTHER_SPLIT, ie.REFERENCE_SET_NAME)
    with pytest.raises(ValueError, match="private, which only admins can analyse"):
        parse({"split": OTHER_SPLIT}, defaults=ViewDefaults(), includes_private_splits=False)


def test_resolve_view_refuses_what_is_not_in_the_models(models, dataset_contexts):
    a, b = models[0].submission.model.id, models[1].submission.model.id
    reference_set = dataset_contexts[DATASET].get_reference_set(SPLIT)
    resolved = _resolve(AnalysisView(DATASET, SPLIT, ie.REFERENCE_SET_NAME, model_id=a,
                                     compare_id=b, cell=(2, 3), attribute_name="Lane width",
                                     segment_id=reference_set.segment_ids[0]),
                        models, dataset_contexts)
    assert resolved.model_b is models[1]
    _resolve(dc.replace(resolved.view, cell=(2, None)), models, dataset_contexts)
    for changes, message in [
            (dict(model_id=999), "has no scored file"),
            (dict(compare_id=a), "cannot be compared"),
            (dict(attribute_name="Nope"), "not scored on the attribute"),
            (dict(cell=(3, 0)), "outside the matrix"),  # 'Lane width' has 3 classes.
            (dict(cell=(0, 4)), "outside the matrix"),
            (dict(cell=(3, None)), "outside the matrix"),
            (dict(segment_id="x"), "not in the evaluation set")]:
        with pytest.raises(ValueError, match=message):
            _resolve(dc.replace(resolved.view, **changes), models, dataset_contexts)
    with pytest.raises(ValueError, match="not among the selected attributes"):
        _resolve(resolved.view, models, dataset_contexts, attributes=["Curvature"])
