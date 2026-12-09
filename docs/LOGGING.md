# Application logging

The desktop entry point configures local newline-delimited JSON logs before
creating the Qt application. Logs are written to the per-user application state
directory (`%LOCALAPPDATA%/HVAC Duct DX/logs` on Windows,
`~/Library/Logs/HVAC Duct DX` on macOS, or
`$XDG_STATE_HOME/hvac-duct-dx` on Linux, defaulting to
`~/.local/state/hvac-duct-dx`).

The active log is limited to 5 MiB and rotates through four backups. Records
include a UTC timestamp, level, logger, message, module, and source line;
exception details are included when present. If the log directory cannot be
created or opened, the application reports the error on stderr and emits
structured logs there instead. Logs are local and may contain paths or
exception messages; review them before sharing.
