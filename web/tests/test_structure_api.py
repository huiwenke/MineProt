"""Structure response normalization and confidence detection regressions."""
import gzip
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import gemmi
from fastapi.testclient import TestClient

from mineprot import settings
from mineprot.app import app
from mineprot.structures import has_confidence, pdb_to_alphacif, pdb_with_chain_ids


def pdb(score=' 85.00', chain=' '):
    return (f'ATOM      1  CA  MET {chain}   1      52.657  62.524  46.193  1.00{score}           C  \n'
            'END\n').encode()


class StructureAPITests(unittest.TestCase):
    def test_missing_chains_are_filled_without_other_changes(self):
        for chain in (' ', '\x00'):
            original = pdb(chain=chain) + b'TER       2      MET     1\n'
            result = pdb_with_chain_ids(original)
            self.assertEqual(result, original[:21] + b'A' + original[22:].replace(
                b'TER       2      MET  ', b'TER       2      MET A'))
            self.assertEqual(pdb_with_chain_ids(result), result)
        self.assertEqual(pdb_with_chain_ids(pdb(chain='B')), pdb(chain='B'))

    def test_confidence_requires_complete_finite_b_factors(self):
        for score in ('      ', ' -1.00', '101.00', '   nan', '   inf', '  0.00'):
            with self.subTest(score=score):
                original = pdb(score)
                self.assertFalse(has_confidence(original))
                converted = pdb_to_alphacif(original)
                block = gemmi.cif.read_string(converted).sole_block()
                self.assertFalse(has_confidence(converted.encode(), cif=True))
                self.assertEqual(len(block.find_values('_ma_qa_metric_local.metric_value')), 0)
        self.assertTrue(has_confidence(pdb('100.00')))
        converted = pdb_to_alphacif(pdb())
        self.assertTrue(has_confidence(converted.encode(), cif=True))
        self.assertFalse(has_confidence(pdb() + pdb('      ')))

    def test_file_api_normalizes_plain_gzip_fcz_and_generated_cif(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(settings, 'REPO_ROOT', Path(directory)):
            repo = Path(directory) / 'demo'
            repo.mkdir()
            original = pdb(chain='\x00')
            (repo / 'plain.pdb').write_bytes(original)
            (repo / 'compressed.pdb.gz').write_bytes(gzip.compress(original))
            (repo / 'packed.fcz').write_bytes(b'FCMPfixture')
            (repo / 'unknown.pdb').write_bytes(pdb('      '))
            with (TestClient(app) as client,
                  patch('mineprot.search.get_document', return_value={}),
                  patch('mineprot.storage.decompress_fcz', return_value=original)):
                for name in ('plain.pdb', 'compressed.pdb', 'compressed.pdb.gz', 'packed.pdb', 'packed.fcz'):
                    with self.subTest(name=name):
                        response = client.get('/api/file/demo/' + name)
                        self.assertEqual(response.status_code, 200)
                        self.assertEqual(response.content[21:22], b'A')
                        self.assertEqual(response.headers['X-MineProt-Confidence'], 'true')
                for name, expected in (('plain.cif', 'true'), ('unknown.cif', 'false')):
                    response = client.get('/api/file/demo/' + name + '?viewer=modern')
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(response.headers['X-MineProt-Confidence'], expected)
                    head = client.head('/api/file/demo/' + name + '?viewer=modern')
                    self.assertEqual(head.headers['X-MineProt-Confidence'], expected)
            self.assertEqual((repo / 'plain.pdb').read_bytes(), original)

    def test_negative_indexed_score_overrides_valid_b_factors(self):
        import base64

        with (TestClient(app) as client,
              patch('mineprot.app.read_file', return_value=pdb()),
              patch('mineprot.search.get_document') as document):
            for score, expected in ((-1, 'false'), (-0.5, 'false'), (0, 'true'),
                                    (85, 'true'), (None, 'true')):
                document.return_value = {'score': score}
                for method in ('GET', 'HEAD'):
                    response = client.request(method, '/api/file/demo/A2RUC4.pdb.gz')
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(response.headers['X-MineProt-Confidence'], expected)
                    document.assert_called_with('demo', base64.b64encode(b'A2RUC4').decode())
            document.side_effect = RuntimeError('Elasticsearch is unavailable')
            response = client.get('/api/file/demo/A2RUC4.pdb')
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers['X-MineProt-Confidence'], 'false')
