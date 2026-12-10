The module `$module_id` (target $mcu, framework $framework) does not compile. Fix it.

COMPILER OUTPUT
$errors

CURRENT FILES
$code

Rules:
- Fix every error; keep the public API (names prefixed `${module_id}_`) unless the error is in the API itself.
- Header keeps the include guard `${module_guard}_H`; the source includes "$module_id.h" first.
- Do not add dependencies on other modules or vendor headers that were not already included.

Respond in exactly this format:
###HEADER###
<complete corrected header>
###SOURCE###
<complete corrected source>
