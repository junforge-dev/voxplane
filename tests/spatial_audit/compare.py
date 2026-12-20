"""Compare Slicer artifacts without equating different grids or frame groups.
Usage: PYTHONPATH=src:tests python -m spatial_audit.compare CASE_ROOT
"""
import json
from pathlib import Path
import sys
import numpy as np
from voxplane.core.dicom_scanner import DicomFolderScanner
from voxplane.core.volume_manager import VolumeManager
from voxplane.core.nrrd_exchange import read_segmentation
from .slicer_evidence import compare_images


def compare(root):
    root=Path(root);results=[]
    for manifest_path in sorted(root.glob('*/case.json')):
        case=manifest_path.parent;manifest=json.loads(manifest_path.read_text())
        required={g.name for g in case.glob('group-*') if (g/'segmentation.seg.nrrd').exists()}
        if not manifest.get("real") and manifest.get("expected_volume", True):
            required.update(f"group-{phase}" for phase in range(manifest["case"]["phases"]))
        result=dict(case=case.name,comparisons=[],exchange=[],image_status='blocked',
                    exchange_status='blocked' if required else 'not_requested')
        source=case/'slicer-result.json'
        if not source.exists():
            result.update(status='blocked',reason='Slicer result missing');results.append(result);continue
        slicer=json.loads(source.read_text());result['slicer_version']=slicer['slicer']
        if not manifest.get('expected_volume',True):
            verified = case / "voxplane-result.json"
            if not verified.exists() or json.loads(verified.read_text()).get("status") != "expected_unsupported":
                result.update(status="blocked", reason="Product did not verify rejection of the invalid grid")
                results.append(result)
                continue
            result.update(status='explicitly_unsupported',reason='VoxPlane rejects irregular or incomplete geometry',
                slicer_corrections=[dict(warning=x.get('warning'),transform=x.get('transform'),shape=x.get('shape')) for x in slicer['dicom']])
            results.append(result);continue
        try:
            result["comparisons"] = compare_images(case, manifest, slicer)
        except (OSError, KeyError, ValueError, TypeError, IndexError) as error:
            result["comparisons"] = [dict(status="blocked", reason=f"Incomplete audit evidence: {error}")]
        recorded = {}
        for record in slicer.get("exchange", []):
            recorded.setdefault(record.get("group"), []).append(record.get("status"))
        # Slicer rewrites the segmentation. Reload through the product importer.
        for name in sorted(required):
            group=case/name
            path=group/'slicer-return.seg.nrrd'
            if (not path.is_file() or not (group/"segmentation.seg.nrrd").is_file()
                    or recorded.get(name) != ["pass"]):
                result['exchange'].append(dict(group=name,status='blocked',reason='Incomplete or ambiguous segmentation exchange'))
                continue
            try:
                paths=[case/f['path'] for f in manifest['files']]
                scan=list(DicomFolderScanner().scan_files(paths,folder=case))[-1]
                sources=json.loads((group/'sources.json').read_text())
                identities={(Path(s['path']).name,s['frame']) for s in sources}
                matches=[(s,None) for s in scan.series if {(i.path.name,i.frame_index) for i in s.instances}==identities]
                if not matches:
                    matches=[(s,p.phase_identifier) for s in scan.series for p in s.phases if {(i.path.name,i.frame_index) for i in p.instances}==identities]
                series,phase=matches[0]
                volume=VolumeManager().get_or_build(series,phase);records,evaluations=read_segmentation(path,volume)
                masks=np.load(group/'masks.npz')
                assert len(records)==len(masks.files)
                for i,record in enumerate(records):
                    dense=np.zeros(volume.modality_pixels.shape,bool)
                    dense[tuple(slice(int(a),int(a)+n) for a,n in zip(record['mask_offset'],record['mask'].shape))]=record['mask']
                    np.testing.assert_array_equal(dense,masks[f'mask{i}'])
                result['exchange'].append(dict(group=group.name,status='pass',masks=len(records)))
            except Exception as error:
                result['exchange'].append(dict(group=group.name,status='blocked',reason=f'Segmentation return validation failed: {error}'))
        if slicer.get('exchange_error'):result['exchange_error']=slicer['exchange_error']
        states={x['status'] for x in result['comparisons']}
        result["image_status"] = next(
            (state for state in ("mismatch", "blocked", "definition_difference", "pass") if state in states),
            "blocked",
        )
        passed={x['group'] for x in result['exchange'] if x['status']=='pass'}
        result['exchange_status']=('blocked' if slicer.get('exchange_error') or required != passed or set(recorded) != required
                                   else 'pass' if required else 'not_requested')
        result['status']='blocked' if result['exchange_status']=='blocked' else result['image_status']
        results.append(result)
    (root/'comparison.json').write_text(json.dumps(results,indent=2))
    for result in results:print(result['case'],result['status'],len(result['exchange']))
    return results

if __name__ == "__main__":
    checks = compare(sys.argv[1])
    allowed = {"pass", "definition_difference", "explicitly_unsupported"}
    sys.exit(0 if checks and all(check["status"] in allowed for check in checks) else 1)
