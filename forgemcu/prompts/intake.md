Turn the user's description of an embedded system into a ForgeMCU firmware spec.

USER DESCRIPTION
$description

Output a single JSON object, nothing else, with these fields:
- "project_name": short title
- "target_mcu": the MCU or board named by the user; use "generic" if none is named
- "description": one or two sentences
- "optimization_goal": one of "speed", "size", "power", "balanced"
- "safety_critical": true/false
- "modules": 1–8 items, each {"id": lowercase snake_case starting with a letter, "type": one of sensor|actuator|comm|storage|display|power|safety|timer|input|protocol|control, "interface": e.g. I2C|SPI|UART|GPIO|ADC|PWM|CAN or null, "description": what it does, "requirements": [specific, testable statements]}

Only include modules the description implies; do not invent extra features.
$feedback
