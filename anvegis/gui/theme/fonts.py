"""Font choices, one per job (all ship with Windows; the rest of each list are fallbacks for other systems).

UI       - buttons, menus, lists, labels            Tahoma
HEADING  - titles, names, section labels            Trebuchet MS
CHAT     - the text inside message bubbles          Calibri
MONO     - fingerprints, keys, technical values     Consolas
"""

UI = '"Tahoma", "Verdana", "DejaVu Sans", "Liberation Sans", sans-serif'
HEADING = '"Trebuchet MS", "Tahoma", "DejaVu Sans", "Liberation Sans", sans-serif'
CHAT = '"Calibri", "Carlito", "Candara", "DejaVu Sans", "Liberation Sans", sans-serif'
MONO = '"Consolas", "Lucida Console", "DejaVu Sans Mono", "Liberation Mono", monospace'

BASE_PT = 9  # default text size (Tahoma reads well small); chat text is set larger on purpose
CHAT_PT = 11
