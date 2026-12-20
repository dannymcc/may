from datetime import date
from io import BytesIO
import json
import pytest
from PIL import Image
from app import db
from app.models import (User, Vehicle, Garage, GarageMember, FuelLog, Expense, OdometerReading)
from app.services.mileage_history import history
from app.services.backup_restore import restore_backup, BackupError


def account(name, role='editor'):
    user = User(username=name, email=f'{name}@example.com', role=role, api_key='may_'+name)
    user.set_password('Password123!')
    db.session.add(user); db.session.flush()
    return user


def login(client, user):
    client.get('/auth/logout')
    assert client.post('/auth/login', data={'username':user.username,'password':'Password123!'}).status_code==302


@pytest.fixture
def garage_data(app, test_user, sample_vehicle):
    owner=account('garage-owner')
    viewer=account('garage-viewer')
    editor=account('garage-editor')
    outsider=account('garage-outsider')
    garage=Garage(owner_id=owner.id,name='Private garage')
    db.session.add(garage); db.session.flush()
    # The original vehicle owner has read-only garage access. Legacy flags
    # must not accidentally grant editors or outsiders additional rights.
    sample_vehicle.garage=garage;sample_vehicle.is_shared=True
    sample_vehicle.shared_users.append(outsider)
    for user, role in [(test_user,'viewer'),(viewer,'viewer'),(editor,'editor')]:
        db.session.add(GarageMember(garage_id=garage.id,user_id=user.id,role=role))
    db.session.add(FuelLog(vehicle_id=sample_vehicle.id,user_id=test_user.id,date=date(2026,1,1),odometer=100,volume=10,total_cost=15))
    db.session.commit()
    return garage,owner,viewer,editor,outsider,sample_vehicle


def test_legacy_sharing_is_retained_and_restored(app, garage_data, test_user):
    garage,owner,viewer,editor,outsider,vehicle=garage_data
    assert vehicle not in outsider.get_all_vehicles()
    assert vehicle in viewer.get_all_vehicles() and vehicle in owner.get_all_vehicles()
    db.session.delete(db.session.get(GarageMember,(garage.id,test_user.id)));db.session.commit()
    assert vehicle not in test_user.get_all_vehicles()  # Original ownership cannot bypass garage membership.
    vehicle.garage=None;db.session.commit()
    assert vehicle in test_user.get_all_vehicles() and vehicle in outsider.get_all_vehicles()


@pytest.mark.parametrize('api', [False,True])
def test_viewer_cannot_edit_or_delete_source_record(client, garage_data, api):
    garage,owner,viewer,editor,outsider,vehicle=garage_data
    log=vehicle.fuel_logs.first()
    if api:
        response=client.patch(f'/api/v1/fuel/{log.id}',headers={'Authorization':'Bearer '+viewer.api_key},json={'total_cost':999})
        assert response.status_code==403
    else:
        login(client,viewer)
        client.post(f'/fuel/{log.id}/edit',data={'volume':'10','total_cost':'999','odometer':'100'})
    assert db.session.get(FuelLog,log.id).total_cost==15


def test_destination_vehicle_cannot_bypass_readonly_source(client, garage_data):
    garage,owner,viewer,editor,outsider,vehicle=garage_data
    other=Vehicle(owner_id=viewer.id,name='Writable',vehicle_type='car');db.session.add(other);db.session.commit()
    login(client,viewer)
    log=vehicle.fuel_logs.first()
    client.post(f'/fuel/{log.id}/edit',data={'vehicle_id':other.id,'odometer':100,'total_cost':999})
    assert db.session.get(FuelLog,log.id).vehicle_id==vehicle.id


def test_garage_editor_can_log_but_not_manage_members(client,garage_data):
    garage,owner,viewer,editor,outsider,vehicle=garage_data
    login(client,editor)
    response=client.post('/fuel/new',data={'vehicle_id':vehicle.id,'date':'2026-02-01','odometer':'200','volume':'10','price_per_unit':'2'})
    assert response.status_code==302
    assert vehicle.fuel_logs.count()==2
    assert client.post(f'/garages/{garage.id}/members',data={'username':outsider.username,'role':'editor'}).status_code==403
    assert db.session.get(GarageMember,(garage.id,outsider.id)) is None


def test_global_viewer_role_caps_garage_editor(client,garage_data):
    garage,owner,viewer,editor,outsider,vehicle=garage_data
    editor.role='viewer';db.session.commit();login(client,editor)
    client.post('/fuel/new',data={'vehicle_id':vehicle.id,'date':'2026-02-01','odometer':'200','volume':'10'})
    assert vehicle.fuel_logs.count()==1


def test_removing_member_revokes_pages_api_and_exports(client,garage_data):
    garage,owner,viewer,editor,outsider,vehicle=garage_data
    login(client,viewer)
    assert client.get(f'/vehicles/{vehicle.id}/summary.png').status_code==200
    db.session.delete(db.session.get(GarageMember,(garage.id,viewer.id)));db.session.commit()
    assert client.get(f'/garages/{garage.id}').status_code==404
    assert client.get(f'/vehicles/{vehicle.id}/summary.png').status_code==404
    assert client.get(f'/api/v1/vehicles/{vehicle.id}',headers={'Authorization':'Bearer '+viewer.api_key}).status_code==404
    exported=client.get('/api/export/json').get_json()
    assert not exported['vehicles']


def test_selected_garage_filters_lists_but_not_backups(client,garage_data):
    garage,owner,viewer,editor,outsider,vehicle=garage_data
    second=Garage(owner_id=editor.id,name='Work');db.session.add(second);db.session.flush()
    car=Vehicle(owner_id=editor.id,name='Other work vehicle',vehicle_type='car',garage_id=second.id)
    db.session.add(car);db.session.commit();login(client,editor)
    assert client.post('/garages/select',data={'garage':garage.id}).status_code==302
    body=client.get('/vehicles/').get_data(as_text=True)
    assert 'Other work vehicle' not in body and vehicle.name in body
    assert len(client.get('/api/export/json').get_json()['vehicles'])==2
    assert client.post('/garages/select',data={'garage':'999999'}).status_code==403


def test_owner_manages_member_roles_and_assignment(auth_client, test_user, sample_vehicle):
    response=auth_client.post('/garages/',data={'name':'Home'});assert response.status_code==302
    garage=Garage.query.one();other=account('new-member');db.session.commit()
    assert auth_client.post(f'/garages/{garage.id}/members',data={'username':other.username,'role':'viewer'}).status_code==302
    assert auth_client.post(f'/garages/{garage.id}/vehicles',data={'vehicle_id':sample_vehicle.id}).status_code==302
    assert sample_vehicle in other.get_all_vehicles()
    auth_client.post(f'/garages/{garage.id}/members',data={'username':other.username,'role':'remove'})
    assert sample_vehicle not in other.get_all_vehicles()
    auth_client.post(f'/garages/{garage.id}/vehicles',data={'vehicle_id':sample_vehicle.id,'remove':'1'})
    assert sample_vehicle.garage_id is None


def test_standalone_reading_updates_latest_and_blocks_unit_change(auth_client,test_user,sample_vehicle):
    response=auth_client.post(f'/vehicles/{sample_vehicle.id}/mileage',data={'date':'2026-01-01','reading':'1234.5','notes':'Recorded'})
    assert response.status_code==302
    assert sample_vehicle.get_last_odometer()==1234.5 and sample_vehicle.has_odometer_readings()
    assert OdometerReading.query.one().notes=='Recorded'
    assert auth_client.get(f'/vehicles/{sample_vehicle.id}/mileage').status_code==200


@pytest.mark.parametrize('value',['NaN','inf','-1','abc','100000000'])
def test_invalid_manual_reading_is_rejected(auth_client,sample_vehicle,value):
    auth_client.post(f'/vehicles/{sample_vehicle.id}/mileage',data={'date':'2026-01-01','reading':value})
    assert OdometerReading.query.count()==0


def test_chart_period_estimates_and_decreasing_readings(app,test_user,sample_vehicle):
    for day,reading in [(date(2026,1,1),100),(date(2026,2,1),410),(date(2026,3,1),400)]:
        db.session.add(OdometerReading(vehicle_id=sample_vehicle.id,user_id=test_user.id,date=day,reading=reading))
    db.session.commit();chart=history(sample_vehicle)
    assert chart['readings']==[100,410,400] and chart['decreases']
    assert chart['monthly']['values']==[310]
    assert sum(chart['weekly']['values'])==pytest.approx(310,.01)
    assert history(sample_vehicle,date(2026,1,10),date(2026,1,19))['monthly']['values']==[100]


def test_summary_png_and_jpeg_have_expected_formats(auth_client,sample_vehicle):
    for ext,format in [('png','PNG'),('jpeg','JPEG')]:
        response=auth_client.get(f'/vehicles/{sample_vehicle.id}/summary.{ext}')
        assert response.status_code==200
        image=Image.open(BytesIO(response.data));assert image.format==format and image.size==(1200,1000)
        assert 'no-store' in response.headers['Cache-Control']


def test_backup_roundtrip_preserves_readings_and_grouping(auth_client,test_user,sample_vehicle):
    garage=Garage(owner_id=test_user.id,name='Home');db.session.add(garage);db.session.flush()
    sample_vehicle.garage=garage;sample_vehicle.custodian='Parent'
    db.session.add(OdometerReading(vehicle_id=sample_vehicle.id,user_id=test_user.id,date=date(2026,1,1),reading=500))
    db.session.commit();data=auth_client.get('/api/export/json').get_json()
    receiver=account('restore-user');db.session.commit()
    summary=restore_backup(data,receiver)
    restored=receiver.get_all_vehicles()[0]
    assert restored.custodian=='Parent' and restored.garage.name=='Home'
    assert restored.odometer_readings.one().reading==500
    restore_backup(data,receiver)
    assert restored.odometer_readings.count()==1


def test_restore_cannot_mutate_original_owner_readonly_car(app,garage_data,test_user):
    garage,owner,viewer,editor,outsider,vehicle=garage_data
    data={'vehicles':[{'name':vehicle.name,'make':vehicle.make,'model':vehicle.model,'year':vehicle.year,'vehicle_type':vehicle.vehicle_type,'odometer_readings':[{'date':'2026-01-01','reading':999}]}]}
    with pytest.raises(BackupError):restore_backup(data,test_user)
    assert OdometerReading.query.count()==0


def test_known_upload_url_obeys_garage_access(app, client, garage_data, tmp_path):
    from app.models import Attachment, AppSettings
    garage,owner,viewer,editor,outsider,vehicle=garage_data
    app.config['UPLOAD_FOLDER']=str(tmp_path)
    (tmp_path/'private.png').write_bytes(b'image')
    (tmp_path/'brand.png').write_bytes(b'brand')
    vehicle.image_filename='private.png';db.session.commit()
    AppSettings.set('logo_filename','brand.png')
    assert client.get('/api/uploads/private.png').status_code==404
    assert client.get('/api/uploads/brand.png').status_code==200
    login(client,viewer)
    assert client.get('/api/uploads/private.png').status_code==200
    db.session.delete(db.session.get(GarageMember,(garage.id,viewer.id)));db.session.commit()
    assert client.get('/api/uploads/private.png').status_code==404


def test_transfer_and_empty_delete_preserve_vehicles(client,garage_data):
    garage,owner,viewer,editor,outsider,vehicle=garage_data
    login(client,owner)
    client.post(f'/garages/{garage.id}/delete')
    assert db.session.get(Garage,garage.id) is not None
    response=client.post(f'/garages/{garage.id}/owner',data={'username':editor.username})
    assert response.status_code==302 and garage.owner_id==editor.id
    assert garage.role_for(owner)=='editor'
    login(client,editor)
    client.post(f'/garages/{garage.id}/vehicles',data={'vehicle_id':vehicle.id,'remove':'1'})
    garage_id=garage.id
    client.post(f'/garages/{garage.id}/delete')
    assert db.session.get(Garage,garage_id) is None
    assert db.session.get(Vehicle,vehicle.id) is not None


def test_garage_editor_updates_vehicle_through_api(client,garage_data):
    garage,owner,viewer,editor,outsider,vehicle=garage_data
    response=client.patch(f'/api/v1/vehicles/{vehicle.id}',headers={'Authorization':'Bearer '+editor.api_key},json={'name':'Updated in garage'})
    assert response.status_code==200 and vehicle.name=='Updated in garage'


def test_garage_migration_preserves_old_records_and_recovery_columns(monkeypatch):
    import importlib.util
    from pathlib import Path
    import sqlalchemy as sa
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    path=Path(__file__).resolve().parents[1]/'migrations/versions/c8f301b6a925_garages_and_odometer_history.py'
    spec=importlib.util.spec_from_file_location('garage_migration',path)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    with sa.create_engine('sqlite://').begin() as connection:
        connection.execute(sa.text('CREATE TABLE users (id INTEGER PRIMARY KEY)'))
        connection.execute(sa.text('INSERT INTO users VALUES (1)'))
        connection.execute(sa.text('CREATE TABLE vehicles (id INTEGER PRIMARY KEY, name TEXT, garage_id INTEGER)'))
        connection.execute(sa.text("INSERT INTO vehicles VALUES (1,'Existing',NULL)"))
        monkeypatch.setattr(module,'op',Operations(MigrationContext.configure(connection)))
        module.upgrade();module.upgrade()
        assert connection.execute(sa.text('SELECT name, garage_id, custodian FROM vehicles')).one()==('Existing',None,None)
        assert any(fk['constrained_columns']==['garage_id'] for fk in sa.inspect(connection).get_foreign_keys('vehicles'))
        module.downgrade()
        assert connection.execute(sa.text('SELECT name FROM vehicles')).scalar()=='Existing'


def test_backup_empty_garage_repeat_restore_does_not_grant_members(auth_client,test_user):
    garage=Garage(owner_id=test_user.id,name='Empty garage');db.session.add(garage);db.session.flush()
    receiver=account('empty-restore');member=account('original-member')
    db.session.add(GarageMember(garage_id=garage.id,user_id=member.id,role='editor'));db.session.commit()
    data=auth_client.get('/api/export/json').get_json()
    assert len(data['garages'])==1 and not data['vehicles']
    first=restore_backup(data,receiver);second=restore_backup(data,receiver)
    copies=Garage.query.filter_by(owner_id=receiver.id).all()
    assert len(copies)==1 and copies[0].name=='Empty garage' and not copies[0].members
    assert first['warnings'] and second['garages']['added']==0


def test_api_key_role_cannot_be_bypassed_by_owner_session(client,garage_data):
    garage,owner,viewer,editor,outsider,vehicle=garage_data
    login(client,owner)
    log=vehicle.fuel_logs.first()
    response=client.patch(f'/api/v1/fuel/{log.id}',headers={'Authorization':'Bearer '+viewer.api_key},json={'total_cost':999})
    assert response.status_code==403 and log.total_cost==15


def test_future_legacy_readings_do_not_overflow_period_buckets(app,test_user,sample_vehicle):
    db.session.add_all([OdometerReading(vehicle_id=sample_vehicle.id,user_id=test_user.id,date=date(2026,1,1),reading=100),
                        OdometerReading(vehicle_id=sample_vehicle.id,user_id=test_user.id,date=date(9999,12,31),reading=200)])
    db.session.commit()
    assert history(sample_vehicle)['readings']==[100]


def test_deleted_editor_preserves_readings_on_another_users_vehicle(app,garage_data):
    garage,owner,viewer,editor,outsider,vehicle=garage_data
    reading=OdometerReading(vehicle_id=vehicle.id,user_id=editor.id,date=date.today(),reading=123)
    db.session.add(reading);db.session.commit()
    db.session.delete(editor);db.session.commit()
    db.session.expire_all()
    assert reading.reading==123 and reading.user_id is None and reading.vehicle_id==vehicle.id


def test_restore_preserves_precise_readings_and_source_unit(app,test_user):
    data={'user_preferences':{'distance_unit':'km'},'vehicles':[{'name':'Metric history','odometer_readings':[
        {'date':'2026-01-01','reading':10.0001,'notes':'same'},
        {'date':'2026-01-01','reading':10.0002,'notes':'same'}]}]}
    first=restore_backup(data,test_user);second=restore_backup(data,test_user)
    vehicle=Vehicle.query.filter_by(name='Metric history').one()
    assert vehicle.get_effective_odometer_unit()=='km'
    assert sorted(r.reading for r in vehicle.odometer_readings)==[10.0001,10.0002]
    assert first['odometer_readings']['added']==2 and second['odometer_readings']['added']==0


def test_copied_empty_garage_remains_idempotent_after_source_deleted(app,test_user):
    source=Garage(owner_id=test_user.id,name='Original');db.session.add(source);db.session.commit()
    receiver=account('copy-receiver');db.session.commit()
    data={'garages':[{'name':source.name,'identity':source.identity}]}
    restore_backup(data,receiver)
    db.session.delete(source);db.session.commit()
    restore_backup(data,receiver)
    assert Garage.query.filter_by(owner_id=receiver.id).count()==1


@pytest.mark.parametrize('target,expected',[
    ('/reminders/?completed=true&type=service','/reminders/?completed=true&type=service'),
    ('https://evil.example/vehicles/','/dashboard'),
    ('//evil.example/vehicles/','/dashboard'),
    ('http://[','/dashboard'),
])
def test_selection_preserves_only_local_collection_filters(auth_client,target,expected):
    response=auth_client.post('/garages/select',data={'garage':'all','next':target})
    assert response.status_code==302 and response.location==expected


def test_hour_history_renders_estimate_between_observations(auth_client,test_user,sample_vehicle):
    sample_vehicle.tracking_unit='hours'
    db.session.add_all([OdometerReading(vehicle_id=sample_vehicle.id,user_id=test_user.id,date=date(2026,1,1),reading=100),
                       OdometerReading(vehicle_id=sample_vehicle.id,user_id=test_user.id,date=date(2026,2,1),reading=410)])
    db.session.commit()
    response=auth_client.get(f'/vehicles/{sample_vehicle.id}/mileage?from=2026-01-10&to=2026-01-19')
    assert response.status_code==200
    assert b'id="mileage-chart"' in response.data and b'Weekly hours' in response.data and b'Monthly hours' in response.data


def test_readonly_selection_does_not_hide_create_garage(client,garage_data):
    garage,owner,viewer,editor,outsider,vehicle=garage_data
    login(client,viewer)
    client.post('/garages/select',data={'garage':garage.id})
    assert b'Create garage' in client.get('/garages/').data


def test_future_readings_do_not_inflate_current_annual_usage(app,test_user,sample_vehicle):
    from datetime import timedelta
    today=date.today()
    sample_vehicle.annual_mileage_limit=10000
    sample_vehicle.annual_mileage_start_date=today-timedelta(days=30)
    db.session.add_all([OdometerReading(vehicle_id=sample_vehicle.id,user_id=test_user.id,date=today-timedelta(days=40),reading=1000),
                       OdometerReading(vehicle_id=sample_vehicle.id,user_id=test_user.id,date=today-timedelta(days=1),reading=1100),
                       OdometerReading(vehicle_id=sample_vehicle.id,user_id=test_user.id,date=today+timedelta(days=30),reading=2000)])
    db.session.commit()
    assert sample_vehicle.get_annual_mileage_stats()['driven']==100


def test_fuelly_resolves_write_permissions_per_target(client,garage_data,test_user):
    garage,owner,viewer,editor,outsider,vehicle=garage_data
    assert client.post('/auth/login',data={'username':test_user.username,'password':'TestPass123!'}).status_code==302
    before=vehicle.fuel_logs.count()
    def upload(name):
        return client.post('/api/import/fuelly',data={'file':(BytesIO(f'Name,Odometer\n{name},123\n'.encode()),'fuelly.csv')})
    assert upload(vehicle.name).status_code==302
    assert vehicle.fuel_logs.count()==before
    other=Vehicle(owner_id=test_user.id,name='Writable import',vehicle_type='car');db.session.add(other);db.session.commit()
    assert upload(other.name).status_code==302 and other.fuel_logs.count()==1
    db.session.delete(db.session.get(GarageMember,(garage.id,test_user.id)));db.session.commit()
    upload(vehicle.name)
    assert vehicle.fuel_logs.count()==before


def test_restore_rejects_incompatible_units_without_mutating_existing(app,test_user,sample_vehicle):
    sample_vehicle.odometer_unit='mi';db.session.commit()
    data={'user_preferences':{'distance_unit':'km'},'vehicles':[{'name':sample_vehicle.name,'make':sample_vehicle.make,'model':sample_vehicle.model,'year':sample_vehicle.year,'odometer_readings':[{'date':'2026-01-01','reading':1000}]}]}
    with pytest.raises(BackupError,match='incompatible meter units'):
        restore_backup(data,test_user)
    assert sample_vehicle.get_effective_odometer_unit()=='mi' and sample_vehicle.odometer_readings.count()==0


def test_restored_garage_identity_survives_transfer_and_source_deletion(app,test_user):
    source=Garage(owner_id=test_user.id,name='Source');db.session.add(source);db.session.commit()
    receiver=account('repeat-receiver');third=account('transfer-recipient');db.session.commit()
    data={'garages':[{'name':source.name,'identity':source.identity}]}
    restore_backup(data,receiver)
    transferred=Garage.query.filter_by(owner_id=receiver.id).one();transferred.owner_id=third.id;db.session.commit()
    restore_backup(data,receiver);restore_backup(data,receiver)
    db.session.delete(source);db.session.commit()
    restore_backup(data,receiver)
    assert Garage.query.filter_by(owner_id=receiver.id).count()==1 and transferred.owner_id==third.id


def test_restore_finds_owned_copy_after_earlier_copy_deleted(app,test_user):
    source=Garage(owner_id=test_user.id,name='Source');db.session.add(source);db.session.commit()
    receiver=account('gap-receiver');third=account('gap-recipient');db.session.commit()
    data={'garages':[{'name':source.name,'identity':source.identity}]}
    restore_backup(data,receiver)
    earlier=Garage.query.filter_by(owner_id=receiver.id).one();earlier.owner_id=third.id;db.session.commit()
    restore_backup(data,receiver)
    retained=Garage.query.filter_by(owner_id=receiver.id).one()
    db.session.delete(earlier);db.session.commit()
    restore_backup(data,receiver)
    assert Garage.query.filter_by(owner_id=receiver.id).one().id==retained.id


def test_upgrade_preserves_ungrouped_upload_urls_and_assignment_protects_them(app,client,test_user,sample_vehicle,tmp_path):
    from app.models import Attachment,Document
    app.config['UPLOAD_FOLDER']=str(tmp_path)
    for name in ('legacy.png','receipt.png','legacy.pdf','unlinked.png'):
        (tmp_path/name).write_bytes(name.encode())
    sample_vehicle.image_filename='legacy.png'
    test_user.api_key='may_legacy-upload-rehearsal'
    db.session.add(Document(vehicle_id=sample_vehicle.id,user_id=test_user.id,title='Legacy document',document_type='other',filename='legacy.pdf',original_filename='legacy.pdf',file_type='pdf'))
    db.session.add(Attachment(vehicle_id=sample_vehicle.id,filename='receipt.png',file_type='png',original_filename='receipt.png'))
    db.session.commit()
    for name in ('legacy.png','receipt.png','legacy.pdf','unlinked.png'):
        assert client.get('/api/uploads/'+name).status_code==200
    garage=Garage(owner_id=test_user.id,name='New private garage');db.session.add(garage)
    sample_vehicle.garage=garage;db.session.commit()
    for name in ('legacy.png','receipt.png','legacy.pdf'):
        assert client.get('/api/uploads/'+name).status_code==404
        assert client.get('/api/uploads/'+name,headers={'Authorization':'Bearer '+test_user.api_key}).status_code==200
    sample_vehicle.garage=None;db.session.commit()
    assert client.get('/api/uploads/legacy.png').status_code==200


def test_quick_reading_respects_garage_viewer(client, garage_data):
    garage, owner, viewer, editor, outsider, vehicle = garage_data
    login(client, viewer)
    client.post(f'/vehicles/{vehicle.id}/mileage', data={'quick': 'list', 'reading': '500'})
    assert OdometerReading.query.count() == 0


def test_active_scope_is_a_compact_link_only_on_filtered_lists(client, garage_data):
    garage, owner, viewer, editor, outsider, vehicle = garage_data
    login(client, editor)
    assert b'data-testid="garage-scope"' not in client.get('/fuel/').data
    client.post('/garages/select', data={'garage': garage.id})
    html = client.get('/fuel/').get_data(as_text=True)
    assert 'data-testid="garage-scope"' in html and garage.name in html
    assert 'id="active-garage"' not in html
    assert b'data-testid="garage-scope"' not in client.get(f'/vehicles/{vehicle.id}').data


@pytest.mark.parametrize('role,expected', [('viewer', 403), ('editor', 200)])
def test_photo_editor_respects_garage_roles(client, app, garage_data, tmp_path, role, expected):
    garage, owner, viewer, editor, outsider, vehicle = garage_data
    app.config['UPLOAD_FOLDER'] = str(tmp_path)
    login(client, viewer if role == 'viewer' else editor)
    image = BytesIO()
    Image.new('RGB', (100, 100), 'blue').save(image, 'PNG')
    image.seek(0)
    response = client.post(f'/vehicles/{vehicle.id}/image', data={'image': (image, 'crop.png')}, headers={'Accept': 'application/json'})
    assert response.status_code == expected
    assert bool(vehicle.image_filename) == (expected == 200)
