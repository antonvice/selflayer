import json
from pathlib import Path
import sys
import tempfile
import unittest
import uuid
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import studio_api
import studio_recipes as recipes
import studio_training as train


class StudioTrainTests(unittest.TestCase):
    def test_raw_document_provenance_and_manual_columns(self):
        def check(columns):
            with patch.object(train, 'api', return_value=dict(columns=columns, requires_manual_mapping=True,
                                                               detected_format='unknown')):
                return train.inspect_source({'local_datasets':['/from/studio']})
        self.assertEqual(check(['source_file', 'text'])['format'], 'raw')
        self.assertFalse(check(['text','expected_result'])['ready'])
        self.assertEqual(check(['prompt','completion'])['mapping'], {'prompt':'user','completion':'assistant'})

    def test_start_validates_inventory_and_uses_studio_run_identity(self):
        models = [dict(id='local/llm', kind='language', path='/studio/base', format='mlx')]
        rows = [dict(id='example', path='/studio/example.jsonl')]
        spec = dict(model=models[0]['id'], source='local',dataset='example',length='steps',count=1,
                    rank=2,batch=1,context=128,accumulation=1,rate=0.0002,requestId=str(uuid.uuid4()))
        calls = []
        def api(path, body, **kwargs):
            calls.append((path,body))
            if 'check-format' in path: return dict(columns=['prompt','completion'])
            return {'job_id':'job1','status':'queued'}
        with patch.object(train,'model_list',return_value=models), patch.object(train,'datasets',return_value=rows), patch.object(train,'api',side_effect=api):
            self.assertEqual(train.start(spec)['id'],'job1')
            body=calls[-1][1]
            self.assertEqual((body['model_name'],body['model_local_path']),('local/llm','/studio/base'))
            self.assertFalse(body['is_decision'])
            self.assertEqual((body['start_request_id'], body['local_datasets'],body['max_steps']), (spec['requestId'],['/studio/example.jsonl'],1))
            with self.assertRaises(ValueError):
                train.start(dict(spec,dataset='/another/file'))
            with self.assertRaises(ValueError):
                train.start(dict(spec,rate=float('nan')))

    def test_model_inventory_excludes_partial_and_voice(self):
        def item(name,partial=False):
            return dict(id=name,model_id=name,partial=partial,capabilities=dict(can_train=True,can_chat=True,supports_lora=True))
        with patch.object(train, 'hub', return_value={'models':[item('Studio/text-base'),item('mlx-community/qwen-tts-4bit'),item('Studio/incomplete',True)]}):
            self.assertEqual([r['id'] for r in train.model_list() if r['kind']=='language'],['Studio/text-base'])

    def test_saved_recipe_edit_collision_and_private_provider_fields(self):
        record = dict(name='Example',updatedAt=77,payload=dict(recipe={
            'model_providers':[dict(name='provider',api_key='PRIVATE-EXAMPLE',endpoint='https://example.org')],
            'columns':[dict(name='out',column_type='expression',expr='{{ text }}')]},ui={'extra':'preserved'}))
        self.assertNotIn('PRIVATE-EXAMPLE', json.dumps(recipes.describe(record)))
        with self.assertRaisesRegex(ValueError,'changed in Studio'):
            recipes.apply_changes(record, dict(version=76))
        out=recipes.apply_changes(record,dict(version=77,edits={'out':'{{ text | upper }}'},rows=3))
        self.assertEqual(out['payload']['recipe']['columns'][0]['expr'],'{{ text | upper }}')
        self.assertEqual(out['payload']['ui'],{'extra':'preserved'})
        self.assertEqual(out['payload']['recipe']['model_providers'][0]['api_key'],'PRIVATE-EXAMPLE')

    def test_preview_cap_and_validation_before_launch(self):
        rec=dict(name='Example',payload=dict(recipe={'columns':[dict(name='text',column_type='expression',expr='a')]},run={}))
        with patch.object(recipes,'load',return_value=rec), patch.object(recipes,'api',side_effect=[{'valid':True},{'job_id':'a1'}]) as call:
            out=recipes.execute(dict(ref={},action='preview',rows=400))
            self.assertEqual(out['id'],'a1')
            self.assertEqual(call.call_args.args[1]['run']['rows'],5)
        with patch.object(recipes,'load',return_value=rec), patch.object(recipes,'api',return_value=dict(valid=False,errors=[{'message':'Missing seed'}])) as call:
            with self.assertRaisesRegex(ValueError,'Missing seed'): recipes.execute(dict(ref={},action='full',rows=4))
            self.assertEqual(call.call_count,1)

    def test_only_full_build_exposes_matching_dataset(self):
        state={'job_id':'a1','status':'completed','execution_type':'full','artifact_path':'/datasets/recipe_one'}
        sets=[dict(id='wrong',source='recipe',path='/datasets/recipe_one2/parquet-files'),
              dict(id='right',source='recipe',path='/datasets/recipe_one/parquet-files')]
        with patch.object(recipes,'api',return_value=state),patch.object(recipes,'datasets',return_value=sets):
            self.assertEqual(recipes.job({'id':'a1'})['job']['dataset'],'right')
            state['execution_type']='preview'
            self.assertNotIn('dataset',recipes.job({'id':'a1'})['job'])

    def test_streamed_upload_replays_and_has_correct_length(self):
        with tempfile.TemporaryDirectory() as d:
            f=Path(d)/'training.jsonl';f.write_bytes(b'x'*700000)
            body=studio_api._Multipart(f,{'block_id':'abc'})
            raw=b''.join(body)
            self.assertEqual(len(raw),body.length)
            self.assertEqual(raw,b''.join(body))
            self.assertIn(b'name="block_id"\r\n\r\nabc',raw)
            self.assertLessEqual(max(map(len, body)),256*1024)
