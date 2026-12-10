Write host-side unit tests for module `$module_id`.

CODE UNDER TEST
$code

Requirements:
- Plain C99, single file, no external test framework; include "$module_id.h".
- `int main(void)` runs every test and returns the number of failures (0 = pass).
- Cover normal operation, invalid parameters (NULL, out of range) and call-order errors.
- Do not touch real hardware; only call the module's public API.

Respond in exactly this format:
###TEST_CODE###
<C test file>
###TEST_CASES###
<Markdown table: ID | Case | Expected>
