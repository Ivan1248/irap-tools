"""Statistics of an evaluation set: its road sequences and road length, and the class
distribution of each attribute (`irap_data.reports.statistics.AttributeDistribution`). They
describe the labels that the scores of the set are computed from."""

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
    """Statistics of an evaluation set.

    Attributes:
        sequence_lengths: (S,) int64, the number of segments of each road sequence of the set.
        road_length_m: The summed length of the segments that have road data.
        attribute_to_distribution: Attribute -> its class distribution, in vocabulary order.
    """

    sequence_lengths: np.ndarray
    road_length_m: float
    attribute_to_distribution: T.Mapping[str, AttributeDistribution]


def compute_evaluation_set_statistics(
        evaluation_set: ie.EvaluationSet,
        segment_id_to_road_data: T.Mapping[str, T.Mapping[str, T.Any]]) -> EvaluationSetStatistics:
    """Compute the statistics of an evaluation set.

    Args:
        segment_id_to_road_data: `irap_data.metadata.IRAPMetadata.segment_id_to_road_data`.

    Raises:
        ValueError: If the road data of a segment has no location
            (`irap_data.reports.statistics.compute_road_length_m`).
    """
    vocabulary = evaluation_set.vocabulary
    labels = np.stack([evaluation_set.class_indices[a] for a in vocabulary.attribute_names],
                      axis=1)
    sequence_indices = evaluation_set.segment_sequence_indices
    distributions = compute_attribute_distributions(vocabulary, labels, sequence_indices)
    return EvaluationSetStatistics(
        sequence_lengths=np.bincount(sequence_indices,
                                     minlength=len(evaluation_set.sequence_ids)),
        road_length_m=compute_road_length_m(evaluation_set.segment_ids, segment_id_to_road_data),
        attribute_to_distribution={d.attribute: d for d in distributions})
