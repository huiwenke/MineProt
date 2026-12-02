"""AF2 residue and AF3 ligand token mapping must survive confidence export rounding."""
import unittest

from mineprot.pae import residue_map
from mineprot.structures import pdb_to_alphacif


CIF = b'''data_prediction
loop_
_entity_poly.entity_id
_entity_poly.type
1 'polypeptide(L)'
loop_
_atom_site.group_PDB
_atom_site.id
_atom_site.type_symbol
_atom_site.label_atom_id
_atom_site.label_alt_id
_atom_site.label_comp_id
_atom_site.label_asym_id
_atom_site.label_entity_id
_atom_site.label_seq_id
_atom_site.auth_asym_id
_atom_site.auth_seq_id
_atom_site.B_iso_or_equiv
_atom_site.pdbx_PDB_model_num
ATOM   1 C CA . ALA A 1 1 A 1 89.90 1
HETATM 2 C C1 . LIG B 2 . B 1 94.98 1
HETATM 3 O O1 . LIG B 2 . B 1 92.63 1
'''


def metadata():
    return {'token_chain_ids': ['A', 'B', 'B'], 'token_res_ids': [1, 1, 1],
            'atom_chain_ids': ['A', 'B', 'B'], 'atom_plddts': [90.0, 94.99, 92.61]}


class PaeMappingTests(unittest.TestCase):
    def test_af3_export_rounding_preserves_ligand_atom_selection(self):
        residues, warning = residue_map(CIF, 3, metadata())
        self.assertEqual(warning, '')
        self.assertTrue(all(r['observed'] for r in residues))
        self.assertEqual([r['kind'] for r in residues], ['protein', 'ligand', 'ligand'])
        self.assertEqual(residues[1]['query'], {
            'label_asym_id': 'B', 'label_comp_id': 'LIG', 'auth_seq_id': 1,
            'label_atom_id': ['C1'],
        })
        self.assertEqual(residues[2]['query']['label_atom_id'], ['O1'])

    def test_af3_exact_confidence_still_maps(self):
        data = metadata()
        data['atom_plddts'] = [89.90, 94.98, 92.63]
        residues, warning = residue_map(CIF, 3, data)
        self.assertEqual(warning, '')
        self.assertTrue(all(r['observed'] for r in residues))

    def test_incompatible_atom_order_or_confidence_is_still_rejected(self):
        for field, value in (('atom_chain_ids', ['B', 'A', 'B']),
                             ('atom_plddts', [90, 70, 92.61])):
            with self.subTest(field=field):
                data = metadata()
                data[field] = value
                residues, warning = residue_map(CIF, 3, data)
                self.assertTrue(residues[0]['observed'])
                self.assertFalse(any(r['observed'] for r in residues[1:]))
                self.assertIn('2 of 3 tokens', warning)

    def test_af2_sequence_mapping_and_confidence_metrics_are_preserved(self):
        pdb = b''.join(
            f'ATOM  {i:5d}  CA  {comp} A{i:4d}      52.657  62.524  46.193  1.00 85.00           C  \n'.encode()
            for i, comp in enumerate(('MET', 'ALA', 'SER'), 1)
        ) + b'END\n'
        cif = pdb_to_alphacif(pdb).encode()
        residues, warning = residue_map(cif, 3, {'pae': [[0] * 3] * 3})
        self.assertEqual(warning, '')
        self.assertEqual(''.join(r['letter'] for r in residues), 'MAS')
        self.assertTrue(all(r['observed'] for r in residues))
        self.assertIn(b'_ma_qa_metric_local.metric_value', cif)
