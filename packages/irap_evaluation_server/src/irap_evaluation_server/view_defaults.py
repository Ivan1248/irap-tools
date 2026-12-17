"""The default view: the dataset, split and evaluation set of a page whose link does not name
them. Admins can choose them (`display_settings`).

After a change of the view, the URL of a page names them also if they are the defaults, so that a
shared link shows the same scores after admins change the defaults.
"""

import dataclasses as dc
import typing as T

import irap_evaluation as ie
from irap_data.metadata import TRAINING_SPLIT

#: The parts of the default view, the fields of `ViewDefaults`.
ViewDefaultName = T.Literal["dataset", "split", "evaluation_set"]


@dc.dataclass(frozen=True)
class ViewDefaults:
    """The default view of the pages.

    Attributes:
        dataset: The default dataset, or None for the first one of the configuration.
        split: The default split, or None for the first one that is not `TRAINING_SPLIT`.
        evaluation_set: The default evaluation set, a shared one, on which methods can be compared
            and which the Datasets page can describe.
    """

    dataset: str | None = None
    split: str | None = None
    evaluation_set: str = ie.FULL_SET_NAME

    def select_dataset(self, dataset_names: T.Sequence[str]) -> str:
        """Select `dataset` if it is among the datasets that a page can show, at least one, or
        else the first of them."""
        return self.dataset if self.dataset in dataset_names else dataset_names[0]

    def select_split(self, split_names: T.Sequence[str]) -> str:
        """Select `split` if it is among the splits that a page can show, at least one, or else
        the first of them that is not `TRAINING_SPLIT`, if any."""
        if self.split in split_names:
            return self.split
        return next((s for s in split_names if s != TRAINING_SPLIT), split_names[0])
