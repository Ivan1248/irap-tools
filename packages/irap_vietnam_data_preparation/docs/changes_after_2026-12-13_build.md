# Changes after the 2026-12-13 build

Version: 2026-12-20

## Summary

The build `iRAP-Vietnam-2026-12-20` is the 2026-12-13 build with the Area type classes named as in the iRAP Coding Manual: code 1 is "Rural" and code 2 "Urban". The earlier builds, and the `attribute_metadata.json` of the releases, name code 1 "Urban" and code 2 "Rural".

The codes and their order in `attribute_value_to_irap_number` are unchanged, so the labels and class indices are those of the 2026-12-13 build. Only the class names change. They matter where the names are read, e.g. in the prompts of vision-language models and in reports and figures.

## Evidence

- The iRAP Coding Manual (Drive on Right, p. 74 and the summary table on p. 98) has Rural = 1 and Urban = 2.
- The coding table has only codes, and the names come only from `attribute_metadata.json`.
- Against driver-side Land use, the codes follow the manual. In this build, code 1 is 35 % undeveloped and 30 % farming land, and code 2 is 31 % residential and 40 % commercial. In iRAP-BH, code 1 is 77 % undeveloped and 18 % farming land, and code 2 is 65 % residential and 11 % commercial.

## Build and files

The build was made on daisy like the 2026-12-13 build, with `parse_coding_tables.py --roadside-fill-as-missing` and `build_metadata.py` (README, steps 3 and 4). The inputs are those of the 2026-12-13 build, except `_raw/attribute_metadata.json`, in which the names of the two Area type classes are swapped. The build keeps the `splits.json` of the 2026-12-13 build.

`compare_metadata.py` finds no difference to the 2026-12-13 build except the class names in `attribute_metadata.json` and the directory name in `build_report.json`. The other generated files and `_work/rows.parquet` are byte-identical.

The images are not copied: `FRAMES` is a relative symlink to `../iRAP-Vietnam-2026-12-13/FRAMES`. The build is in `~/data/datasets/iRAP-Vietnam-2026-12-20` on daisy, goldberry and rosie.
