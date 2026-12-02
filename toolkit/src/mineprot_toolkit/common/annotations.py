import json
import re
import threading
from itertools import islice
from urllib.parse import quote

import requests
from Bio.Align import PairwiseAligner, substitution_matrices
from Bio.Seq import Seq
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


REST_URL = "https://rest.uniprot.org"
_HTTP = threading.local()
_KB_ACCESSION = re.compile(
    r"(?:[OPQ][0-9][A-Z0-9]{3}[0-9]|[A-NR-Z][0-9](?:[A-Z][A-Z0-9]{2}[0-9]){1,2})"
    r"(?:-[1-9][0-9]*)?"
)


def _rest_get(dataset, accession):
    """Retry transient failures; only 404 means that an entry was not found."""
    if not hasattr(_HTTP, "session"):
        client = requests.Session()
        retry = Retry(
            total=2, backoff_factor=0.5, allowed_methods=frozenset(["GET"]),
            status_forcelist=[429, 500, 502, 503, 504], raise_on_status=False,
        )
        client.mount("https://", HTTPAdapter(max_retries=retry))
        _HTTP.session = client
    url = f"{REST_URL}/{dataset}/{quote(accession, safe='')}.json"
    try:
        response = _HTTP.session.get(
            url, headers={"Accept": "application/json"}, timeout=(10, 30)
        )
    except requests.RequestException as exc:
        raise RuntimeError(f"UniProt REST request failed for {dataset}/{accession}: {exc}") from exc
    if response.status_code not in (200, 404):
        raise RuntimeError(
            f"UniProt REST returned HTTP {response.status_code} for {dataset}/{accession}"
        )
    return response


def get_uniprotkb(accession):
    """Get a UniProtKB entry; callers consume the UniProt REST JSON schema."""
    return _rest_get("uniprotkb", accession)


def get_uniparc(upi):
    """Get a UniParc sequence archive entry, not a UniProtKB protein record."""
    return _rest_get("uniparc", upi)


def _entry(response):
    try:
        data = response.json()
    except ValueError as exc:
        raise RuntimeError("UniProt REST returned invalid JSON") from exc
    if not isinstance(data, dict):
        raise RuntimeError("UniProt REST returned an invalid entry")
    return data


def get_afdb(accession):
    """
    Get annotations from AFDB API.
    :param accession: Candidate UniProt accession, str
    :return: JSON response from AFDB API, obj
    """
    headers = {"Accept": "application/json"}
    request_url = "https://alphafold.com/api/prediction/" + accession
    retry = 0
    while retry < 3:
        try:
            response = requests.get(url=request_url, headers=headers, timeout=10)
            return response
        except Exception:
            retry += 1


def fix_accession(identifier):
    """Extract accessions from A3M, UniRef, UniProt FASTA and AFDB headers."""
    fields = identifier.strip().lstrip(">").split()
    if not fields:
        return ""
    accession = fields[0]
    if accession.startswith(("sp|", "tr|")):
        accession = accession.split("|")[1]
    if accession.startswith("AF-"):
        match = re.match(r"AF-(.+?)-F[0-9]+(?:-|$)", accession)
        if match:
            accession = match[1]
    return re.sub(r"^UniRef(?:100|90|50)_", "", accession)


def _dataset(accession):
    if re.fullmatch(r"UPI[0-9A-F]{10}", accession):
        return "uniparc"
    if _KB_ACCESSION.fullmatch(accession):
        return "uniprotkb"
    return None


def _append(descriptions, *values):
    for value in values:
        if isinstance(value, str) and value.strip() and value not in descriptions:
            descriptions.append(value)


def _kb_annotation(entry):
    accession = entry.get("primaryAccession")
    if not accession or entry.get("entryType") == "Inactive":
        return None
    protein = entry.get("proteinDescription", {})
    names = [protein.get("recommendedName", {}), *protein.get("submissionNames", [])]
    name = next((n.get("fullName", {}).get("value") for n in names
                 if n.get("fullName", {}).get("value")), None)
    if not name:
        return None
    descriptions = [name, accession]
    for reference in entry.get("uniProtKBCrossReferences", []):
        properties = {p.get("key"): p.get("value") for p in reference.get("properties", [])}
        if reference.get("database") == "GO":
            _append(descriptions, reference.get("id"), properties.get("GoTerm"))
        elif reference.get("database") == "InterPro":
            _append(descriptions, reference.get("id"), properties.get("EntryName"))
    return {"homolog": accession, "database": "uniprotkb", "description": descriptions}


def _uniparc_annotation(entry):
    upi = entry.get("uniParcId")
    if not upi:
        return None
    # UniParc names are annotations from source records, not UniProtKB names.
    references = sorted(
        (r for r in entry.get("uniParcCrossReferences", []) if r.get("active") is not False),
        key=lambda r: r.get("database") != "RefSeq",
    )
    named = next((r for r in references if r.get("proteinName")), None)
    descriptions = []
    if named:
        _append(descriptions, named["proteinName"], named.get("id"))
    for feature in entry.get("sequenceFeatures", []):
        group = feature.get("interproGroup", {})
        _append(descriptions, group.get("id"), group.get("name"))
    if not descriptions:
        return None
    _append(descriptions, upi)
    return {"homolog": upi, "database": "uniparc", "description": descriptions}


def uniprot_to_mineprot(identifier_list, max_msa):
    """Find the first annotated homolog, routing KB accessions and UPIs separately."""
    seen = set()
    for identifier in islice(identifier_list, max_msa):
        accession = fix_accession(identifier)
        dataset = _dataset(accession)
        if dataset is None or accession in seen:
            continue
        seen.add(accession)
        response = get_uniparc(accession) if dataset == "uniparc" else get_uniprotkb(accession)
        if response.status_code == 404:
            continue
        entry = _entry(response)
        annotation = _uniparc_annotation(entry) if dataset == "uniparc" else _kb_annotation(entry)
        if annotation is not None:
            return annotation
    return {"homolog": "", "database": "", "description": []}


def afdb_to_mineprot(identifier_list):
    """
    Find the first annotated homolog in candidate list
    :param identifier_list: Candidate homolog list, list
    :param max_msa: Max number of candidate msas to use for annotation, int
    :return: Formatted annotations, dict
    """
    result_json = {"homolog": "", "database": "", "description": []}
    for identifier in identifier_list:
        accession = fix_accession(identifier)
        response = get_afdb(accession)
        if response.status_code == 200:
            response_json = json.loads(response.text)
            result_json["homolog"] = response_json[0]["uniprotAccession"]
            result_json["description"].append(response_json[0]["uniprotDescription"])
            result_json["database"] = "afdb"
            break
    return result_json


def align_sequences(seq1, seq2):
    aligner = PairwiseAligner()
    aligner.mode = "local"
    aligner.substitution_matrix = substitution_matrices.load("BLOSUM62")
    aligner.gap_score = -10
    aligner.extend_gap_score = -0.5
    alignments = aligner.align(seq1, seq2)
    alignment = alignments[0]
    start = alignment.aligned[0][0][0] + 1
    end = alignment.aligned[0][-1][1] + 1
    sequence_identity = str(alignment).count("|") / alignment.shape[1] * 100
    coverage = (end - start + 1) / len(seq1)
    return {
        "start": int(start),
        "end": int(end),
        "sequenceIdentity": float(sequence_identity),
        "coverage": float(coverage),
        "alignment": alignment,
    }


def make_beacon_metadata(seq, confidence_avg_local_score, created_date, identifier_list, max_msa):
    """
    Generate metadata for 3D-Beacons client
    :param seq: Sequence, str
    :param identifier_list: Candidate UniProt homolog list, list
    :param max_msa: Max number of candidate msas to use for annotation, int
    :return: Metadata, json
    """
    result_json = {
        "mappingAccession": "",
        "mappingAccessionType": "uniprot",
        "start": 0,
        "end": 0,
        "modelCategory": "Ab initio",
        "modelType": "single",
        "confidenceType": "pLDDT",
        "confidenceAvgLocalScore": confidence_avg_local_score,
        "createdDate": created_date,
        "sequenceIdentity": 0.0,
        "coverage": 0.0,
    }
    for identifier in islice(identifier_list, max_msa):
        accession = fix_accession(identifier)
        # 3D-Beacons mappingAccessionType is UniProtKB; a UPI is not interchangeable.
        if _dataset(accession) != "uniprotkb":
            continue
        response = get_uniprotkb(accession)
        if response.status_code == 404:
            continue
        entry = _entry(response)
        sequence = entry.get("sequence", {}).get("value")
        if not sequence or not entry.get("primaryAccession") or entry.get("entryType") == "Inactive":
            continue
        align_json = align_sequences(Seq(sequence), Seq(seq))
        result_json["mappingAccession"] = entry["primaryAccession"]
        for field in ("start", "end", "sequenceIdentity", "coverage"):
            result_json[field] = align_json[field]
        break
    return result_json
