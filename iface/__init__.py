"""Interface: a standalone, user-controlled desktop bridge for Grok Bot.

Grok Bot reaches this PC only through approved one-shot shell commands. Each
command is one `interface-cli.exe <verb>` call. The Interface window has to be
open for any command to run, and it shows every action live with Pause, Kill,
and an optional approve-each-action mode. There is no network listener.
"""
__version__ = "0.1.0"
