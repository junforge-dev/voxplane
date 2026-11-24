"""Workspace records for source- and phase-specific CT analysis."""
from math import isfinite

from voxplane.core.nodule_detection import validate_candidates


def group_key(volume, phase):
    return f'{volume.series_uid}/{phase}/{volume.fingerprint}'


def validate_state(groups):
    if not isinstance(groups, dict) or len(groups) > 4096:
        raise ValueError('Invalid CT analysis workspace')
    for key, group in groups.items():
        if not isinstance(group, dict) or not set(group) <= {'nodules', 'radiomics', 'selectedCandidate'}:
            raise ValueError('Invalid CT analysis group')
        reports = group.get('radiomics', {})
        if not isinstance(reports, dict) or len(reports) > 4096:
            raise ValueError('Invalid radiomics report list')
        for mask_id, report in reports.items():
            if (not isinstance(report, dict) or report.get('maskId') != mask_id
                    or not isinstance(report.get('features'), list) or not 1 <= len(report['features']) <= 4096
                    or not isinstance(report.get('source'), dict) or not isinstance(report.get('settings'), dict)
                    or not all(isinstance(report.get(k), str) for k in ('engine', 'version', 'simpleitk_version',
                        'numpy_version', 'preset', 'completed_at', 'limitations', 'maskName'))):
                raise ValueError('Invalid radiomics report')
            source = report['source']
            if (source.get('segmentation_id') != mask_id or source.get('series_uid') != report.get('series')
                    or source.get('source_fingerprint') != report.get('fingerprint')
                    or source.get('phase') != report.get('phase')
                    or not isinstance(source.get('mask_sha256'), str) or len(source['mask_sha256']) != 64
                    or not all(isinstance(source.get(k), list) and len(source[k]) == 3
                               and all(type(v) is int for v in source[k])
                               for k in ('mask_offset_kji', 'mask_shape_kji'))):
                raise ValueError('Invalid radiomics segmentation source')
            for row in report['features']:
                if (not isinstance(row, dict) or set(row) != {'name', 'unit', 'value'}
                        or not isinstance(row['name'], str) or not isinstance(row['unit'], str)
                        or type(row['value']) not in (float, int) or not isfinite(row['value'])):
                    raise ValueError('Invalid radiomics feature')
        results = list(reports.values())
        if 'nodules' in group:
            detection = group['nodules']
            if not isinstance(detection, dict) or 'affine' not in detection or 'shape' not in detection:
                raise ValueError('Invalid nodule detection record')
            validate_candidates(detection, detection['affine'], detection['shape'])
            for row in detection['candidates']:
                if 'corners_lps_mm' not in row or row.get('review', 'pending') not in ('pending', 'accepted', 'dismissed'):
                    raise ValueError('Invalid candidate review')
            results.append(detection)
        if 'selectedCandidate' in group:
            index = group['selectedCandidate']
            if type(index) is not int or not 0 <= index < len(group.get('nodules', {}).get('candidates', [])):
                raise ValueError('Invalid selected candidate')
        for result in results:
            phase = result.get('phase')
            if (not isinstance(result.get('series'), str) or not isinstance(result.get('fingerprint'), str)
                    or not isinstance(result.get('completed'), str) or (phase is not None and type(phase) is not int)
                    or key != f"{result['series']}/{phase}/{result['fingerprint']}"):
                raise ValueError('Invalid CT analysis source')
