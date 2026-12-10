Implement the firmware module `$module_id` as a C99 header/source pair.

MODULE
$module

PROJECT CONTEXT
MCU: $mcu — framework: $framework — optimization goal: $optimization
All modules in the project: $module_ids

ARCHITECTURE (excerpt)
$architecture

REFERENCE MATERIAL
$knowledge

Requirements:
- Header `$module_id.h`: include guard `${module_guard}_H`, a `${module_id}_status_t` enum, and public prototypes prefixed `${module_id}_`.
- Source `$module_id.c`: `#include "$module_id.h"` first; file-scope state is `static`.
- Isolate hardware access behind small static functions so the logic compiles on a host for unit tests.

Respond in exactly this format:
###HEADER###
<header contents>
###SOURCE###
<source contents>
