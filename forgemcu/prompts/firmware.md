Write a single $extension sketch for $mcu ($framework) that integrates all modules.

PROJECT
$spec

ARCHITECTURE (excerpt)
$architecture

REFERENCE MATERIAL
$knowledge

Requirements: setup() initialises every module and reports failures over Serial; loop() is non-blocking (use millis(), never delay() longer than 10 ms).
Respond with one fenced code block containing the complete sketch and nothing else.
