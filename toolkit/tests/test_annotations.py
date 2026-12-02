"""Offline regression checks for the distinct UniProtKB and UniParc REST schemas."""
import json
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import requests

from mineprot_toolkit.common import annotations as anno


def response(data=None, status=200):
    result = requests.Response()
    result.status_code = status
    result._content = json.dumps(data).encode()
    return result


KB = {
    'primaryAccession': 'A0A3M6ULB2',
    'proteinDescription': {'recommendedName': {'fullName': {'value': 'VWFA protein'}}},
    'sequence': {'value': 'MAVK'},
    'uniProtKBCrossReferences': [
        {'database': 'GO', 'id': 'GO:0005515',
         'properties': [{'key': 'GoTerm', 'value': 'F:protein binding'}]},
        {'database': 'InterPro', 'id': 'IPR036465',
         'properties': [{'key': 'EntryName', 'value': 'vWFA_dom_sf'}]},
    ],
}
UPI = {
    'uniParcId': 'UPI0009E45CA4',
    'uniParcCrossReferences': [
        {'database': 'RefSeq', 'id': 'XP_OLD', 'active': False, 'proteinName': 'Old name'},
        {'database': 'Ensembl', 'id': 'ENSP1', 'active': True},
        {'database': 'RefSeq', 'id': 'XP_020600993', 'active': True,
         'proteinName': 'Source protein name'},
    ],
    'sequenceFeatures': [
        {'interproGroup': {'id': 'IPR036465', 'name': 'VWFA superfamily'}},
        {'database': 'PANTHER'},
        {'interproGroup': {'id': 'IPR036465', 'name': 'VWFA superfamily'}},
    ],
}


class UniProtRestTests(unittest.TestCase):
    def test_header_normalization_and_dataset_identity(self):
        cases = {
            '>sp|P12345|NAME details': ('P12345', 'uniprotkb'),
            '>tr|A0A3M6ULB2|NAME': ('A0A3M6ULB2', 'uniprotkb'),
            '>UniRef100_UPI0009E45CA4\t629\t0.838': ('UPI0009E45CA4', 'uniparc'),
            '>UniRef90_P12345': ('P12345', 'uniprotkb'),
            '>UniRef50_A0A3M6ULB2': ('A0A3M6ULB2', 'uniprotkb'),
            '>AF-P12345-2-F1-model_v4': ('P12345-2', 'uniprotkb'),
            '>MGYP000004499980': ('MGYP000004499980', None),
            '': ('', None),
        }
        for header, (accession, dataset) in cases.items():
            with self.subTest(header=header):
                self.assertEqual(anno.fix_accession(header), accession)
                self.assertEqual(anno._dataset(accession), dataset)

    def test_uniprotkb_uses_rest_names_and_reference_properties(self):
        with patch.object(anno, 'get_uniprotkb', return_value=response(KB)) as kb, \
                patch.object(anno, 'get_uniparc') as upi:
            result = anno.uniprot_to_mineprot(['>UniRef100_A0A3M6ULB2\t685'], 10)
        kb.assert_called_once_with('A0A3M6ULB2')
        upi.assert_not_called()
        self.assertEqual(result['homolog'], 'A0A3M6ULB2')
        self.assertEqual(result['database'], 'uniprotkb')
        self.assertEqual(result['description'], ['VWFA protein', 'A0A3M6ULB2', 'GO:0005515',
                                                'F:protein binding', 'IPR036465', 'vWFA_dom_sf'])

    def test_unreviewed_submission_name_without_optional_references(self):
        entry = {'primaryAccession': 'P12345', 'proteinDescription': {
            'submissionNames': [{'fullName': {'value': 'Submitted name'}}]}}
        with patch.object(anno, 'get_uniprotkb', return_value=response(entry)):
            result = anno.uniprot_to_mineprot(['>P12345'], 1)
        self.assertEqual(result['description'], ['Submitted name', 'P12345'])

    def test_uniparc_uses_source_name_and_sequence_features_without_kb_lookup(self):
        with patch.object(anno, 'get_uniparc', return_value=response(UPI)) as upi, \
                patch.object(anno, 'get_uniprotkb') as kb:
            result = anno.uniprot_to_mineprot(['>UniRef100_UPI0009E45CA4'], 10)
        upi.assert_called_once_with('UPI0009E45CA4')
        kb.assert_not_called()
        self.assertEqual(result, {'homolog': 'UPI0009E45CA4', 'database': 'uniparc',
                                 'description': ['Source protein name', 'XP_020600993',
                                                 'IPR036465', 'VWFA superfamily', 'UPI0009E45CA4']})

    def test_uniparc_domains_work_without_a_protein_name(self):
        entry = {'uniParcId': UPI['uniParcId'], 'sequenceFeatures': UPI['sequenceFeatures']}
        with patch.object(anno, 'get_uniparc', return_value=response(entry)):
            result = anno.uniprot_to_mineprot(['>UPI0009E45CA4'], 1)
        self.assertEqual(result['database'], 'uniparc')
        self.assertIn('IPR036465', result['description'])

    def test_not_found_does_not_query_uniparc_with_a_kb_accession(self):
        with patch.object(anno, 'get_uniprotkb', return_value=response(status=404)) as kb, \
                patch.object(anno, 'get_uniparc', return_value=response(UPI)) as upi:
            result = anno.uniprot_to_mineprot(['>P12345', '>UPI0009E45CA4'], 2)
        kb.assert_called_once_with('P12345')
        upi.assert_called_once_with('UPI0009E45CA4')
        self.assertEqual(result['database'], 'uniparc')

    def test_limit_unknown_ids_duplicates_and_inactive_entries(self):
        with patch.object(anno, 'get_uniprotkb', return_value=response({
                'primaryAccession': 'P12345', 'entryType': 'Inactive'})) as kb, \
                patch.object(anno, 'get_uniparc') as upi:
            result = anno.uniprot_to_mineprot(
                ['>MGYP123', '>P12345', '>UniRef100_P12345', '>UPI0009E45CA4'], 3)
        kb.assert_called_once_with('P12345')
        upi.assert_not_called()
        self.assertEqual(result, {'homolog': '', 'database': '', 'description': []})

    def test_endpoint_urls_and_service_failure_are_not_empty_annotations(self):
        client = Mock()
        with patch.object(anno, '_HTTP', SimpleNamespace(session=client)):
            for dataset, accession, helper in [('uniprotkb', 'P12345', anno.get_uniprotkb),
                                               ('uniparc', 'UPI0009E45CA4', anno.get_uniparc)]:
                client.get.return_value = response(status=404)
                self.assertEqual(helper(accession).status_code, 404)
                self.assertEqual(client.get.call_args.args[0],
                                 f'https://rest.uniprot.org/{dataset}/{accession}.json')
            client.get.return_value = response(status=503)
            with self.assertRaisesRegex(RuntimeError, 'HTTP 503'):
                anno.uniprot_to_mineprot(['>P12345'], 1)
            client.get.side_effect = requests.Timeout('Timed out')
            with self.assertRaisesRegex(RuntimeError, 'request failed'):
                anno.get_uniparc('UPI0009E45CA4')

    def test_malformed_json_does_not_silently_look_like_no_match(self):
        bad = response()
        bad._content = b'<html>proxy error</html>'
        with patch.object(anno, 'get_uniprotkb', return_value=bad):
            with self.assertRaisesRegex(RuntimeError, 'invalid JSON'):
                anno.uniprot_to_mineprot(['>P12345'], 1)

    def test_beacon_uses_kb_sequence_value_and_primary_accession(self):
        aligned = {'start': 1, 'end': 4, 'sequenceIdentity': 100., 'coverage': 1.}
        with patch.object(anno, 'get_uniprotkb', return_value=response(KB)) as kb, \
                patch.object(anno, 'get_uniparc') as upi, \
                patch.object(anno, 'align_sequences', return_value=aligned) as align:
            result = anno.make_beacon_metadata('MAVK', 90, '2026-12-02',
                                              ['>UPI0009E45CA4', '>P12345'], 2)
        kb.assert_called_once_with('P12345')
        upi.assert_not_called()
        self.assertEqual(str(align.call_args.args[0]), 'MAVK')
        self.assertEqual(result['mappingAccession'], 'A0A3M6ULB2')
        self.assertEqual(result['mappingAccessionType'], 'uniprot')
        self.assertEqual(result['coverage'], 1.)
