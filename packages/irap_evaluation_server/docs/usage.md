# Evaluation server rules and limits

This reference has the rules and limits that the pages do not show. The Methodology page of the app explains the evaluation sets, metrics, confidence intervals and comparisons.

## Accounts

Users register and sign in with the links in the top bar. Each permission includes those above it:

| Permission | Can |
|---|---|
| view | View and download, like visitors without an account. |
| write | Upload, replace and delete files, create ensembles, add baselines, edit descriptions, names and training data, review labels, and see the action log. |
| admin | Change permissions, remove accounts, grant [dataset downloads](deployment.md#dataset-downloads), change the [display settings](#display-settings), and see the per-class scores, the Analysis page and the images of [private splits](#private-splits). |
| owner | [Update the server](deployment.md#updates), make other accounts owners, and change or remove the accounts of owners. |

- The first account to register is an owner, and later ones can only view. There is always an owner.
- A permission change applies at once, also to open pages. The exception is an open Analysis page of a private split: it keeps its data after the account stops being an admin, until it is reloaded, but no longer shows images.
- A session lasts until 14 days after the browser's first visit.
- Passwords cannot be changed. If a user loses one, an admin removes the account, and the user registers again.
- If no owner can sign in, an administrator of the host can [make another account an owner](recovery.md#make-an-account-an-owner-without-the-app).
- The app does not limit registrations or sign-in attempts, so use long passwords.

## Private splits

The labels and images of the private splits, by default `test` and `unlabeled_test`, are only for admins. Models can be scored on them, and everyone sees the averaged and per-attribute scores and the number of labeled segments. Only admins see their per-class scores, class counts, images and Analysis page, and can review their labels there.

Private splits must be whole split groups, e.g. `test` with `unlabeled_test`, so that the context frames of public segments are public too.

Writers can still infer labels from the scores of chosen predictions. Give write permission only to trusted users. The action log shows who stored which file.

## Models and files

A **model** is identified by the dataset, method name and seed in the header of its [prediction files](../../irap_evaluation/docs/prediction_format.md), and has at most one file per split. A **method** is one training recipe, whose models differ only in the seed and are averaged. So the app requires a seed, and all models of a method must have the same training data.

- **Description:** Markdown. The tables show its first line, so summarize the model there. Editing it on the Method page changes it for all models of the method.
- **Display name:** shown instead of the method name, except in files, URLs and the action log.
- **Training data:** the training splits, early stopping splits and other training datasets. Editing them on the Method page rewrites the headers of the method's files, which changes their SHA-256 but not their scores. Ensembles keep their own training data.

### Uploads

A file is refused if:

- it is not a valid prediction file or is larger than 1 GiB, as are the files of a `.zip` archive together,
- it has no seed, neither in its header nor in the Seed field,
- its dataset is not configured, or the dataset does not have its split, attributes or iRAP codes,
- it has no context offsets and lacks segments of both the reference set and the full set,
- its output kind, context offsets or in-split offsets differ from those of the model's other files,
- its training data differ from those of the method. Unknown training data are filled in from the method.

A file that lacks segments of its model-compatible set, e.g. since it was made with an older metadata build, is accepted with a warning, and the missing segments count as invalid predictions. Files of unlabeled splits are stored but not scored.

A `.zip` archive has the files of one model on several splits. Either all are stored or none. The header fields of the form apply to all of them.

A file of a split that the model already has replaces the stored file. Before anything is stored, the app asks to confirm replaced files, changed header fields, and a changed description or display name. The action log records the original header values.

### Deletion

Deletion is permanent, also of files that an upload or ensemble replaces. To keep a copy, download the model's files as a `.zip` archive, which can be uploaded again. The last file of a model can be deleted only with the model. The action log keeps the actions on deleted models.

## Display settings

Admins choose what the pages show. A change needs no restart or scoring, and open pages show it after a reload.

The **default view** is the dataset, split and evaluation set of a page whose link does not name them, e.g. when it is opened from the navigation:

- The default dataset is the first one in `server.toml` until admins choose another.
- The default split is one name for all datasets. A page that cannot show it, e.g. the Analysis page for a private split, shows its first split other than `train`.
- The default evaluation set is the full set or the reference set. The model-compatible sets cannot be the default, since methods cannot be compared on them in general.

The **main metric** ranks the methods and models, and is the primary metric of the comparisons. Choose it before comparing methods. Hidden metrics are still scored and in the downloaded scores, but a link that names one is refused.

## Analysis

- **Segments of a cell** are listed from the most confident error.
- **Labeling errors** are the labels that the shown models disagree with, the least probable label first (the self-confidence of confident learning). Probabilities are not fully comparable between attributes with different numbers of classes.

### Label reviews

Writers can correct the label of a segment for an attribute, or mark its class as unclear.

- Corrections do not change the labels that files are scored with.
- Each label has one correction, and a later one replaces it.
- If the label has changed since, e.g. in a metadata update, it counts as unreviewed.

The corrections of a split can be downloaded as a hard prediction file of the method `label-review`. Its header lists the unclear labels in `details["label_review"]["unclear"]`, and the corrections whose attribute or class no longer exists in `details["label_review"]["skipped"]`.

## Ensembles

An ensemble is the weighted mean of the distributions of stored models, as `irap-eval ensemble` computes it. A hard prediction counts as a one-hot distribution.

- It is stored as a model, with a file for each split on which every member has one. These replace all files of an existing model of that name.
- Its training splits are the union of its members'.
- Members that predict different segments or attributes, e.g. due to different context offsets, are refused unless the form is set to combine those that all members predict, or those that any member predicts.

## Baselines

The baselines are made from the class frequencies of the `train` split, as by [`irap-eval baselines`](../../irap_evaluation/docs/evaluation.md#baselines). Add them again after the labels have changed, which replaces their files.

## Coding tables

The Model page exports the files of the chosen splits as one iRAP coding table, as `irap-eval export-coding-table` does. An `.xlsx` table of large splits takes tens of seconds. For probabilistic predictions, it has the probability of each exported code on a second sheet.
