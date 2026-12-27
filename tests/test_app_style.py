import sys
from pathlib import Path
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import studio_api


class DestinationStyle(unittest.TestCase):
    def test_styles_never_send_app_content_and_bypass_code(self):
        with patch.object(studio_api,"request",return_value={"choices":[{"message":{"content":"Done."}}]}) as call:
            self.assertEqual(studio_api.cleanup_text("a && b", "verbatim"), "a && b")
            call.assert_not_called()
            for style,context in [(None,"general"), ("mail","email"), ("chat","chat"), ("unknown","general")]:
                self.assertEqual(studio_api.cleanup_text("hello",style),"Done.")
                self.assertTrue(call.call_args.args[1]["messages"][1]["content"].endswith(f"[Context: {context}]\nhello"))
