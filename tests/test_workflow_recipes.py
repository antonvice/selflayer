from contextlib import closing
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from launcher_files import Catalog
from workflow_recipes import Recipes, event, list_recipes, save, tick


class RecipeTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root=Path(tmp.name)
        self.cat=Catalog(root/"store",[root])
        self.plan=dict(title="Break",trigger="schedule",minutes=60,source="none",query="",message="Stretch",enabled=True)

    def count(self):
        with closing(self.cat.connect()) as db:
            return db.execute("SELECT count(*) FROM index_notices WHERE kind='workflow'").fetchone()[0]

    def test_schedule_edit_stale_and_restart(self):
        r=save(self.cat,None,0,self.plan,now=0)
        tick(self.cat,3599);self.assertEqual(self.count(),0)
        tick(self.cat,3600);tick(self.cat,3600);self.assertEqual(self.count(),1)
        edit=save(self.cat,r["id"],1,{**self.plan,"trigger":"manual","message":"Walk"},now=3601)
        with self.assertRaises(ValueError):save(self.cat,r["id"],1,self.plan)
        self.assertEqual(list_recipes(self.cat),[edit])
        tick(self.cat,10000);self.assertEqual(self.count(),1)
        Recipes(self.cat).command({"action":"run","recipe":r["id"]})
        self.assertEqual(self.count(),2)

    def test_event_with_file_node_and_disabled_recipe(self):
        r=save(self.cat,None,0,{**self.plan,"source":"files","query":"agenda","trigger":"files_added"})
        with closing(self.cat.connect()) as db,db:
            event(db,"files_added",1)
            self.assertEqual(db.execute("SELECT result FROM workflow_runs").fetchone()[0],"No matching files")
            db.execute("INSERT INTO files(path,name,mtime,size,kind,state) VALUES('/fixture','Agenda.txt',1,0,'text','name')")
            event(db,"files_added",2)
            self.assertIn("Agenda.txt",db.execute("SELECT detail FROM index_notices WHERE kind='workflow'").fetchone()[0])
        save(self.cat,r["id"],1,{**r["plan"],"enabled":False})
        with closing(self.cat.connect()) as db,db:event(db,"files_added",3)
        self.assertEqual(self.count(),1)
        for change in [{"source":"shell"},{"minutes":True},{"trigger":"made-up"},{"message":""}]:
            with self.assertRaises(ValueError):save(self.cat,None,0,{**self.plan,**change})

if __name__=="__main__":unittest.main()
