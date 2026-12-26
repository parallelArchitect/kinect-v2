"""Pandas access to Governor-attested KinectTrace derived tables.

Reuses installed Core examine_preserved_evidence; never decodes frames or invokes instruments.
Attestation covers derived reports/tables only, not original hardware bytes.
"""
from __future__ import annotations
from pathlib import Path

class TableEvidenceError(ValueError):
    pass


def _authorized(report_file, cache_dir, *, deep_verify=False):
    from .core import examine_preserved_evidence
    # Reuse the original installed Core/Governor gate; no secondary attestation.
    result = examine_preserved_evidence(report_file, cache_dir=cache_dir, deep_verify=deep_verify)
    if result.get('status') != 'PASS' or result.get('governor', {}).get('status') != 'PASS':
        raise TableEvidenceError('GOVERNOR_NOT_ACCEPTED')
    import json
    report_path = Path(report_file).expanduser().resolve(strict=True)
    with report_path.open(encoding='utf-8') as stream:
        report = json.load(stream)
    refs = report.get('table_evidence')
    if not isinstance(refs, dict) or not refs:
        raise TableEvidenceError('NO_VERIFIED_TABLE_REFERENCES')
    return result, refs


def list_verified_tables(report_file, *, cache_dir, deep_verify=False):
    """Return attested table identities without importing Pandas or reading CSV rows."""
    decision, refs = _authorized(report_file, cache_dir, deep_verify=deep_verify)
    return {'status':'PASS','cache':decision['cache'],
            'tables':{name:{'rows':entry.get('rows'), 'bytes':entry['bytes'],
                            'sha256':entry['sha256']} for name,entry in refs.items()}}


def read_verified_table(report_file, *, cache_dir, table, columns=None,
                        chunksize=None, deep_verify=False):
    """Read one previously attested CSV. Lazy Pandas import; no extra hashing.

    For streaming, chunksize returns a checked chunk iterator; downstream callers
    must not mutate source files while iterating. Metadata guard is not cryptographic.
    """
    decision, refs = _authorized(report_file, cache_dir, deep_verify=deep_verify)
    if table not in refs:
        raise TableEvidenceError(f'TABLE_NOT_ATTESTED {table!r}; available={sorted(refs)}')
    entry = refs[table]
    path = Path(entry['path']).expanduser().resolve(strict=True)
    before = path.stat()
    if before.st_size != entry['bytes']:
        raise TableEvidenceError('TABLE_SIZE_CHANGED_AFTER_GOVERNOR')
    if columns is not None:
        if not isinstance(columns,(tuple,list)) or not columns or any(type(c) is not str for c in columns):
            raise TableEvidenceError('INVALID_COLUMN_SELECTION')
    if chunksize is not None and (type(chunksize) is not int or chunksize <= 0):
        raise TableEvidenceError('INVALID_CHUNK_SIZE')
    import pandas as pd
    kwargs={'usecols':columns, 'low_memory':False}
    if chunksize is not None:
        kwargs.pop('low_memory')
        kwargs['chunksize']=chunksize
        def checked():
            for chunk in pd.read_csv(path, **kwargs):
                now=path.stat()
                if (now.st_dev,now.st_ino,now.st_size,now.st_mtime_ns,now.st_ctime_ns) != (before.st_dev,before.st_ino,before.st_size,before.st_mtime_ns,before.st_ctime_ns):
                    raise TableEvidenceError('TABLE_CHANGED_DURING_STREAM')
                yield chunk
        return checked()
    data=pd.read_csv(path, **kwargs)
    now=path.stat()
    if (now.st_dev,now.st_ino,now.st_size,now.st_mtime_ns,now.st_ctime_ns) != (before.st_dev,before.st_ino,before.st_size,before.st_mtime_ns,before.st_ctime_ns):
        raise TableEvidenceError('TABLE_CHANGED_DURING_READ')
    expected=entry.get('rows')
    if columns is None and type(expected) is int and len(data)!=expected:
        raise TableEvidenceError('ATTESTED_TABLE_ROW_COUNT_MISMATCH')
    data.attrs['kinecttrace_provenance']={'table':table,'sha256':entry['sha256'],
                                        'cache':decision['cache'],'verification_scope':'DERIVED_ARTIFACT'}
    return data
