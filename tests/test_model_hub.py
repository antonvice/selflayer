import io
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import model_hub as h


class ModelHub(unittest.TestCase):
    base = {"repo":"owner/example-GGUF", "format":"gguf", "quant":"Q4_K_M"}
    row = dict(quant="Q4_K_M",label="Q4_K_M",bytes=600,download=700,installed=False,remaining=None)

    def test_estimates_and_transfer_refer_to_one_complete_variant(self):
        raw = dict(quant="Q4_K_M", filename="split-00001-of-00002.gguf", size_bytes=600,
                   download_size_bytes=700, download_remaining_bytes=150, partial=True, downloaded=False)
        with patch.object(h,"hub",return_value={"variants":[raw,dict(raw, quant="old",cleanable=True)],
                                                "has_vision":True, "default_variant":"Q4_K_M"}):
            plan=h.variants("owner/test","gguf")
        self.assertEqual(len(plan["variants"]),1)
        self.assertEqual((plan["variants"][0]["download"],plan["variants"][0]["remaining"]),(700,150))
        with patch.object(h,"variants",return_value=plan), patch.object(h,"free_disk",return_value=200), patch.object(h,"hub") as api:
            h.dispatch(dict(self.base,op="download"))
        api.assert_called_once_with("download",body={"repo_id":self.base["repo"],"gguf_variant":"Q4_K_M","transport_mode":"auto"})

    def test_missing_variant_low_disk_and_existing_download_are_never_submitted(self):
        with patch.object(h,"variants",return_value={"variants":[self.row]}),patch.object(h,"free_disk",return_value=10),patch.object(h,"hub") as api:
            for changes in ({"quant":""},{"quant":"Q8_0"},{}):
                with self.assertRaises(ValueError): h.dispatch({**self.base,"op":"download",**changes})
            api.assert_not_called()
        with patch.object(h,"variants",return_value={"variants":[dict(self.row,installed=True)]}),patch.object(h,"hub") as api:
            self.assertTrue(h.dispatch(dict(self.base,op="download"))["verified"])
            api.assert_not_called()
        with patch.object(h,"variants",return_value={"variants":[self.row]}),patch.object(h,"hub") as api:
            with self.assertRaisesRegex(ValueError,"size changed"): h.dispatch(dict(self.base,op="download",bytes=600))
            api.assert_not_called()

    def test_public_mlx_snapshot_requires_single_unambiguous_checkpoint(self):
        files=[{"rfilename":name,"size":size} for name,size in [("config.json",5),("model.safetensors",500),("tokenizer.json",25),("onnx/model.onnx",900)]]
        def metadata(rows):
            return io.BytesIO(json.dumps({"library_name":"mlx","siblings":rows}).encode())
        with patch.object(h,"urlopen",return_value=metadata(files)):
            v=h.flat_snapshot("owner/Test-4bit","mlx")
        self.assertEqual((v["quant"],v["bytes"],v["download"]),("",500,530))
        with patch.object(h,"urlopen",return_value=metadata(files+[{"rfilename":"8bit/model.safetensors","size":900}])):
            self.assertIsNone(h.flat_snapshot("owner/Test-4bit","mlx"))
        missing_shard=[{"rfilename":"config.json","size":5}]+[
            {"rfilename":f"model-0000{i}-of-00003.safetensors","size":30} for i in (1,3)]
        with patch.object(h,"urlopen",return_value=metadata(missing_shard)):
            self.assertIsNone(h.flat_snapshot("owner/Test","safetensors"))
        with patch.object(h,"urlopen",return_value=metadata(files+[{"rfilename":"alternate.bin","size":500}])):
            self.assertIsNone(h.flat_snapshot("owner/Test","safetensors"))
        with patch.object(h,"variants",return_value={"variants":[v]}),patch.object(h,"free_disk",return_value=1000),patch.object(h,"hub") as api:
            h.dispatch(dict(self.base,op="download",format="mlx",quant=""))
        api.assert_called_once_with("download",body={"repo_id":self.base["repo"],"transport_mode":"auto"})

    def test_download_success_requires_verified_package_and_cancel_is_generation_scoped(self):
        with patch.object(h,"hub",side_effect=[{"state":"complete","generation":1},{"complete_on_disk":False,"expected_bytes":700,"downloaded_bytes":700}]):
            self.assertFalse(h.dispatch(dict(self.base,op="transfer",bytes=700))["verified"])
        with patch.object(h,"hub") as api:
            with self.assertRaises(ValueError): h.dispatch(dict(self.base,op="cancel"))
            h.dispatch(dict(self.base,op="cancel",generation=2))
            api.assert_called_once_with("download/cancel",body={"repo_id":self.base["repo"],"gguf_variant":"Q4_K_M","generation":2})

    def test_invalid_targets_and_uninstalled_quants(self):
        for repo in ("../bad","/tmp/model","https://other", "org/foo?admin"):
            with self.assertRaises(ValueError): h.dispatch(dict(self.base,repo=repo,op="variants"))
        with patch.object(h,"inventory",return_value={"rows":[{"chatId":"owner/test"}]}),patch.object(h.studio,"request",return_value={"id":"other"}):
            with self.assertRaises(ValueError):h.selectable("owner/test:Q8_0")
            self.assertTrue(h.selectable("owner/test"))

    def test_inventory_excludes_specialists_partial_and_unserved_models_from_chat_picker(self):
        ids=["org/llm","org/flux","org/Qwen-TTS-9B","org/unfinished","org/unserved"]
        rows=[dict(model_id=i,load_id=i,capabilities={"can_chat":True},partial=i==ids[3]) for i in ids]
        with patch.object(h.studio,"request",return_value={"data":[{"id":i,"owned_by":"unsloth-studio"} for i in ids[:-1]]}),patch.object(h,"hub",return_value={"models":rows}),patch.object(h,"free_disk",return_value=42):
            data=h.inventory()
        self.assertEqual([r["chatId"] for r in data["rows"] if r["chatId"]],[ids[0]])
        self.assertEqual(len(data["rows"]),5)
