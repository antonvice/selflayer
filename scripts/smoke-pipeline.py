"""Check the packaged native paths without recording, pasting, or executing actions."""
import json
import subprocess
import sys
from pathlib import Path

app = Path(sys.argv[1] if len(sys.argv) > 1 else '/Applications/Selflayer.app')
exe = app / 'Contents/MacOS/whisperpunk'
for flag, text, field, expected in [
    ('--check-text', 'so um i need to like send the the report by uh friday no wait make that thursday', 'text', 'Thursday'),
    ('--check-command', 'Open Calculator', 'action', 'Calculator'),
    ('--check-command', 'Mute sound', 'action', 'Mute sound'),
    ('--check-command', 'Screen on', 'action', 'maximum'),
]:
    result = subprocess.run([str(exe), flag, text], text=True, capture_output=True, timeout=90)
    assert result.returncode == 0, result.stderr
    output = json.loads(result.stdout)
    assert expected in output[field], output
    if flag == '--check-command':
        assert output['executed'] is False
    print(json.dumps(output), flush=True)
for text in ['Do not open Calculator', 'Open Calculator then mute the sound', 'Delete all my files', 'One two three']:
    result = subprocess.run([str(exe), '--check-command', text], text=True, capture_output=True, timeout=90)
    assert result.returncode != 0, (text, result.stdout)
    print('Rejected:', text, flush=True)
