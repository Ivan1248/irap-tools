"""Statistics of evaluation sets, e.g. of one split or of all labeled splits together: their road
sequences and road length, and the class distribution of each attribute
(`irap_data.reports.statistics.AttributeDistribution`). They describe the labels that the scores
of the sets are computed from."""

import dataclasses as dc
import typing as T

import irap_evaluation as ie
import numpy as np
from irap_data.reports.statistics import (
    AttributeDistribution,
    compute_attribute_distributions,
    compute_road_length_m,
)


@dc.dataclass(frozen=True, eq=False)
class EvaluationSetStatistics:
    """Statistics of evaluation sets.

    Attributes:
        sequence_lengths: (S,) int64, the number of segments of each road sequence of the sets.
        road_length_m: The summed length of the segments that have road data.
        attribute_to_distribution: Attribute -> its class distribution, in vocabulary order.
    """

    sequence_lengths: np.ndarray
    road_length_m: float
    attribute_to_distribution: T.Mapping[str, AttributeDistribution]


def compute_evaluation_set_statistics(
        evaluation_sets: T.Sequence[ie.EvaluationSet],
        segment_id_to_road_data: T.Mapping[str, T.Mapping[str, T.Any]]) -> EvaluationSetStatistics:
    """Compute the statistics of the segments of evaluation sets together, e.g. of the sets of
    several splits. A road sequence with segments in several sets is counted once.

    Args:
        evaluation_sets: Of one dataset, with the same vocabulary.
        segment_id_to_road_data: `irap_data.metadata.IRAPMetadata.segment_id_to_road_data`.

    Raises:
        ValueError: Without an evaluation set, for sets with different vocabularies, or if the
            road data of a segment has no location
            (`irap_data.reports.statistics.compute_road_length_m`).
    """
    if not evaluation_sets:
        raise ValueError("No evaluation set to compute the statistics of.")
    vocabulary = evaluation_sets[0].vocabulary
    if any(s.vocabulary != vocabulary for s in evaluation_sets[1:]):
        raise ValueError("The evaluation sets have different vocabularies.")
    labels = np.concatenate([np.stack([s.class_indices[a] for a in vocabulary.attribute_names],
                                      axis=1) for s in evaluation_sets])
    # The sequence IDs are road IDs, the same in every split.
    _, sequence_indices = np.unique(
        np.array([i for s in evaluation_sets for i in s.segment_sequence_ids], dtype=str),
        return_inverse=True)
    distributions = compute_attribute_distributions(vocabulary, labels, sequence_indices)
    return EvaluationSetStatistics(
        sequence_lengths=np.bincount(sequence_indices),
        road_length_m=compute_road_length_m([i for s in evaluation_sets for i in s.segment_ids],
                                            segment_id_to_road_data),
        attribute_to_distribution={d.attribute: d for d in distributions})
