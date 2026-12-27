"""A successful transfer must still represent the patient's selected study."""
from io import BytesIO

import pydicom
import pytest

import test_pacs as web
from test_dimse import peer
from test_pacs import SERIES, STUDY, controller, element, pacs_server, qt_app, wait_until


def query(controller, profile):
    assert controller.saveProfile(profile)
    controller.queryStudies({}, 20)
    wait_until(lambda: not controller.busy, 15000)
    assert len(controller.studies) == 1 and not controller.isError
    controller.selectStudy(STUDY)
    wait_until(lambda: not controller.busy, 15000)


def retrieve(controller, *, conflict, retry=False):
    assert controller.isError == retry and len(controller.series) == 1
    controller.selectAllSeries(True)
    imports = []
    connection = controller.imported.connect(imports.append)
    controller.importSelected()
    assert controller.busy and not controller.isError
    wait_until(lambda: not controller.busy, 15000)
    controller.imported.disconnect(connection)
    files = list(controller._import_root.rglob('*.dcm'))
    if conflict:
        assert not imports and controller.isError
        assert not list(controller._import_root.glob('*'))
        assert controller.selectedCount == 1
        assert controller.message and all(t not in controller.message for t in (
            'PACS-DEMO', 'OTHER-RECORD', 'FACILITY-A', 'FACILITY-B', '1.2.3.34', STUDY))
    else:
        assert not controller.isError and controller.selectedCount == 0
        assert len(imports) == 1 and imports[0].dicom_file_count == len(files) == 3
        assert all(str(pydicom.dcmread(f).SeriesInstanceUID) == SERIES for f in files)


@pytest.mark.parametrize('case', [
    'patient', 'issuer', 'qualifier', 'missing-first', 'series-patient', 'instance-patient',
    'instance-study', 'instance-series', 'compatible', 'no-query-id', 'no-file-issuer',
])
def test_web_checks_the_selected_study_and_every_received_file(controller, pacs_server, monkeypatch, case):
    study = pacs_server.study_rows[0]
    study['00100021'] = element('LO', 'FACILITY-A')
    study['00100024'] = element('SQ', {
        '00400032': element('UT', '1.2.3.34'), '00400033': element('CS', 'ISO')})
    if case == 'patient':
        study['00100020'] = element('LO', 'OTHER-RECORD')
    if case == 'no-query-id':
        del study['00100020']
    if case == 'series-patient':
        pacs_server.series_rows[0]['00100020'] = element('LO', 'OTHER-RECORD')
    if case == 'instance-patient':
        pacs_server.instance_rows[-1]['00100020'] = element('LO', 'OTHER-RECORD')
    if case in ('instance-study', 'instance-series'):
        tag = '0020000D' if case == 'instance-study' else '0020000E'
        pacs_server.instance_rows[-1][tag] = element('UI', STUDY + '.991')
    original = web.dicom_bytes

    def response(index):
        data = pydicom.dcmread(BytesIO(original(index)))
        if case != 'no-file-issuer':
            data.IssuerOfPatientID = 'FACILITY-B' if case == 'issuer' else 'FACILITY-A'
            q = pydicom.Dataset()
            q.UniversalEntityIDType = 'ISO'
            q.UniversalEntityID = '1.2.3.35' if case in ('qualifier', 'missing-first') else '1.2.3.34'
            if case != 'missing-first' or index == 3:
                data.IssuerOfPatientIDQualifiersSequence = [q]
        result = BytesIO()
        data.save_as(result, enforce_file_format=True)
        return result.getvalue()

    monkeypatch.setattr(web, 'dicom_bytes', response)
    query(controller, {'name': 'PACS', 'url': pacs_server.url})
    retrieve(controller, conflict=case not in ('compatible', 'no-query-id', 'no-file-issuer'))
    if case == 'patient':
        # Correction requires fresh evidence, not a stale success or a partial import.
        study['00100020'] = element('LO', 'PACS-DEMO')
        retrieve(controller, conflict=True, retry=True)
        controller.queryStudies({}, 20)
        wait_until(lambda: not controller.busy)
        controller.selectStudy(STUDY)
        wait_until(lambda: not controller.busy)
        retrieve(controller, conflict=False)


@pytest.mark.parametrize('missing', ['study', 'received'])
@pytest.mark.parametrize('case', ['different', 'formatted', 'additional-script', 'anonymous'])
def test_when_an_id_is_missing_a_disagreeing_name_cannot_go_unnoticed(
        controller, pacs_server, monkeypatch, missing, case):
    row = pacs_server.study_rows[0]
    if missing == 'study':
        del row['00100020']
    if case == 'additional-script':
        row['00100010'] = element('PN', {'Ideographic': '山田^太郎'})
    original = web.dicom_bytes

    def response(index):
        data = pydicom.dcmread(BytesIO(original(index)))
        if missing == 'received':
            data.PatientID = ''
        data.SpecificCharacterSet = 'ISO_IR 192'
        data.PatientName = {'different': 'UNRELATED^DEMO', 'formatted': 'Demo^Patient^^',
                            'additional-script': 'Yamada^Taro=山田^太郎', 'anonymous': ''}[case]
        result = BytesIO()
        data.save_as(result, enforce_file_format=True)
        return result.getvalue()

    monkeypatch.setattr(web, 'dicom_bytes', response)
    query(controller, {'name': 'PACS', 'url': pacs_server.url})
    retrieve(controller, conflict=case == 'different')
    assert 'UNRELATED' not in controller.message


@pytest.mark.parametrize('level', ['study', 'series', 'instance', 'agree'])
def test_query_name_forms_are_checked_across_the_entire_download_without_exposing_aliases(
        controller, pacs_server, monkeypatch, level):
    # A study can be displayed in one writing system and sent in another.
    row = pacs_server.study_rows[0]
    del row['00100020']
    row['00100010'] = element('PN', {'Alphabetic': 'Demo^Person', 'Ideographic': '私用^姓名'})
    pacs_server.series_rows[0]['00100010'] = element('PN', {
        'Ideographic': '其他^姓名' if level == 'series' else '私用^姓名'})
    pacs_server.instance_rows[2]['00100010'] = element('PN', {
        'Ideographic': '其他^姓名' if level == 'instance' else '私用^姓名'})
    original = web.dicom_bytes

    def response(index):
        ds = pydicom.dcmread(BytesIO(original(index)))
        ds.PatientID = ''
        ds.SpecificCharacterSet = 'ISO_IR 192'
        ds.PatientName = 'Demo^Person' if level == 'study' else '私用^姓名'
        data = BytesIO()
        ds.save_as(data, enforce_file_format=True)
        return data.getvalue()

    monkeypatch.setattr(web, 'dicom_bytes', response)
    query(controller, {'name': 'PACS', 'url': pacs_server.url})
    assert controller.studies[0]['patientName'] == 'Demo Person'
    assert controller.series
    for item in (*controller.studies, *controller.series):
        assert 'patientNameForms' not in item
        assert '姓名' not in str(item)
    retrieve(controller, conflict=level != 'agree')
    assert all(part not in controller.message for part in ('私用', '其他^姓名', '其他 姓名', 'Person'))


@pytest.mark.parametrize('level', ['series', 'instance'])
def test_query_rejects_an_unlisted_conflicting_name_before_any_file(
        controller, pacs_server, monkeypatch, level):
    row = pacs_server.study_rows[0]
    row.pop('00100020')
    target = pacs_server.series_rows[0] if level == 'series' else pacs_server.instance_rows[2]
    target['00100010'] = element('PN', {'Alphabetic': 'Other^Name'})
    requests = []
    original = web.dicom_bytes

    def track(index):
        requests.append(index)
        return original(index)

    monkeypatch.setattr(web, 'dicom_bytes', track)
    query(controller, {'name': 'PACS', 'url': pacs_server.url})
    retrieve(controller, conflict=True)
    assert not requests
    assert 'Other' not in controller.message


def test_web_does_not_relabel_another_study_as_the_selected_one(controller, pacs_server):
    pacs_server.series_rows[0]['0020000D'] = element('UI', STUDY + '.992')
    query(controller, {'name': 'PACS', 'url': pacs_server.url})
    assert controller.isError and not controller.series and controller.selectedCount == 0
    assert not list(controller._import_root.glob('*'))


@pytest.mark.parametrize('case', ['patient', 'issuer', 'image-patient', 'compatible'])
def test_move_checks_the_selected_study_after_c_store(controller, peer, case):
    peer.study_issuer = 'FACILITY-A'
    if case == 'image-patient':
        peer.image_patient_id = 'OTHER-RECORD'
    for dataset in peer.datasets:
        dataset.IssuerOfPatientID = 'FACILITY-B' if case == 'issuer' else 'FACILITY-A'
        if case == 'patient':
            dataset.PatientID = 'OTHER-RECORD'
    query(controller, dict(name='Loopback', protocol='dimse', host='127.0.0.1', port=peer.port,
                           called_ae='LABPACS', calling_ae='VOXPLANE', listen_host='127.0.0.1',
                           listen_port=peer.destination, timeout=8))
    retrieve(controller, conflict=case != 'compatible')
    if case == 'compatible':
        assert 'IssuerOfPatientID' in peer.requests[0]


@pytest.mark.parametrize('conflict', [False, True])
def test_move_uses_all_returned_name_forms_when_the_image_find_has_no_id(controller, peer, conflict):
    peer.image_patient_name = 'Unrelated^Alias' if conflict else 'Demo^Person=测试^患者'
    for ds in peer.datasets:
        ds.SpecificCharacterSet = 'ISO_IR 192'
        ds.PatientName = '测试^患者'
    query(controller, dict(name='Loopback', protocol='dimse', host='127.0.0.1', port=peer.port,
                           called_ae='LABPACS', calling_ae='VOXPLANE', listen_host='127.0.0.1',
                           listen_port=peer.destination, timeout=8))
    retrieve(controller, conflict=conflict)
    assert 'Unrelated' not in controller.message


@pytest.mark.parametrize('conflict', [False, True])
def test_web_placeholder_number_with_late_name_change(controller, pacs_server, monkeypatch, conflict):
    pacs_server.study_rows[0]['00100020'] = element('LO', '000')
    original = web.dicom_bytes

    def response(index):
        ds = pydicom.dcmread(BytesIO(original(index)))
        ds.PatientID = '000'
        if conflict and int(ds.InstanceNumber) == 3:
            ds.PatientName = 'Unrelated^Alias'
        data = BytesIO()
        ds.save_as(data, enforce_file_format=True)
        return data.getvalue()

    monkeypatch.setattr(web, 'dicom_bytes', response)
    query(controller, {'name': 'PACS', 'url': pacs_server.url})
    retrieve(controller, conflict=conflict)
    assert 'Unrelated' not in controller.message


@pytest.mark.parametrize('conflict', [False, True])
def test_move_placeholder_number_with_late_name_change(controller, peer, conflict):
    peer.study_patient_id = peer.image_patient_id = 'UNKNOWN'
    for ds in peer.datasets:
        ds.SpecificCharacterSet = 'ISO_IR 192'
        ds.PatientID = 'UNKNOWN'
        ds.PatientName = '测试^患者'
    if conflict:
        peer.datasets[-1].PatientName = 'Unrelated^Alias'
    query(controller, dict(name='Loopback', protocol='dimse', host='127.0.0.1', port=peer.port,
                           called_ae='LABPACS', calling_ae='VOXPLANE', listen_host='127.0.0.1',
                           listen_port=peer.destination, timeout=8))
    retrieve(controller, conflict=conflict)
    assert 'Unrelated' not in controller.message
