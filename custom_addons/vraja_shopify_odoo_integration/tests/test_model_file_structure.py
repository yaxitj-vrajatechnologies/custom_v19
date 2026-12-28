"""Enforce model-centric filenames without requiring an Odoo runtime."""
import ast
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]


def model_for(cls):
    """Identify the technical model defined or extended by a class."""
    attrs = {}
    for node in cls.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id in ('_name', '_inherit'):
                    attrs[target.id] = ast.literal_eval(node.value)
    return attrs.get('_name') or attrs.get('_inherit')


class ModelFileStructureTests(unittest.TestCase):
    def test_one_file_per_model(self):
        """Ensure each persistent or transient model has exactly one matching filename."""
        owners = {}
        for directory in ('models', 'wizard'):
            for path in (ROOT / directory).glob('*.py'):
                if path.name == '__init__.py':
                    continue
                tree = ast.parse(path.read_text())
                model_names = {model_for(node) for node in tree.body if isinstance(node, ast.ClassDef)}
                self.assertEqual(len(model_names), 1, str(path))
                model = model_names.pop()
                self.assertIsInstance(model, str)
                self.assertEqual(path.stem, model.replace('.', '_'))
                self.assertNotIn(model, owners)
                owners[model] = path

    def test_every_file_imported_once(self):
        """Ensure model package initialization loads every model file once."""
        for directory in ('models', 'wizard'):
            base = ROOT / directory
            actual = {p.stem for p in base.glob('*.py') if p.name != '__init__.py'}
            init = ast.parse((base / '__init__.py').read_text())
            imports = [a.name for n in init.body if isinstance(n, ast.ImportFrom) and n.level == 1 for a in n.names]
            self.assertSetEqual(actual, set(imports))
            self.assertEqual(len(imports), len(actual))

    def test_manifest_files_exist(self):
        """Check the reorganized XML file list and prevent phase-specific ORM filenames."""
        manifest = ast.literal_eval((ROOT / '__manifest__.py').read_text())
        self.assertEqual(len(manifest['data']), len(set(manifest['data'])))
        for name in manifest['data']:
            self.assertTrue((ROOT / name).is_file(), name)
