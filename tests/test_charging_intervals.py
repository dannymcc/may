from datetime import date,timedelta
import pytest
from app import db
from app.models import Vehicle,ChargingSession

@pytest.fixture
def car(app,test_user):
    vehicle=Vehicle(owner_id=test_user.id,name='Interval EV',vehicle_type='car',fuel_type='electric',odometer_unit='km')
    db.session.add(vehicle);db.session.commit();return vehicle


def charge(car,user,day,odometer,kwh,partial=False,missed=False):
    row=ChargingSession(vehicle_id=car.id,user_id=user.id,date=date(2026,1,1)+timedelta(days=day),odometer=odometer,kwh_added=kwh,is_partial=partial,is_missed=missed,total_cost=kwh/5 if kwh is not None else None)
    db.session.add(row);db.session.flush();return row


def test_opening_energy_is_outside_measured_interval(app,test_user,car):
    charge(car,test_user,0,10000,60)
    end=charge(car,test_user,1,10200,40);db.session.commit()
    assert car.get_average_charging_consumption()==20
    assert end.get_consumption()==20
    assert car.get_total_charging_kwh()==100 and car.get_total_charging_cost()==20


def test_twenty_partial_charges_do_not_advance_completed_average(app,test_user,car):
    charge(car,test_user,0,10000,60)
    previous=charge(car,test_user,1,10200,40)
    for index in range(1,21):charge(car,test_user,index+1,10200+index*5,1,partial=True)
    db.session.commit()
    assert car.get_average_charging_consumption()==20
    assert car.get_charging_consumption_by_id()=={previous.id:20}
    end=charge(car,test_user,22,10400,10);db.session.commit()
    assert end.get_consumption()==15
    assert car.get_average_charging_consumption()==17.5
    assert all(row.start_soc is None and row.end_soc is None for row in car.charging_sessions)


def test_missed_charge_excludes_only_its_span_and_recovers(app,test_user,car):
    charge(car,test_user,0,10000,60)
    good=charge(car,test_user,1,10200,40)
    charge(car,test_user,2,10300,10,partial=True,missed=True)
    interrupted=charge(car,test_user,3,10400,20)
    recovered=charge(car,test_user,4,10800,40);db.session.commit()
    assert interrupted.get_consumption() is None
    assert car.get_charging_consumption_by_id()=={good.id:20,recovered.id:10}
    assert car.get_average_charging_consumption()==pytest.approx(80/600*100)


def test_missing_on_reference_does_not_invalidate_next_span(app,test_user,car):
    charge(car,test_user,0,10000,60)
    interrupted=charge(car,test_user,1,10200,40,missed=True)
    end=charge(car,test_user,2,10400,20);db.session.commit()
    assert interrupted.get_consumption() is None and end.get_consumption()==10


def test_only_partials_or_one_reference_has_no_consumption(app,test_user,car):
    charge(car,test_user,0,10000,30,partial=True)
    charge(car,test_user,1,10100,20)
    charge(car,test_user,2,10200,10,partial=True);db.session.commit()
    assert car.get_average_charging_consumption() is None


@pytest.mark.parametrize('bad_field,bad_value',[('kwh_added',None),('kwh_added',-1),('odometer',None)])
def test_unknown_or_invalid_data_excludes_span(app,test_user,car,bad_field,bad_value):
    charge(car,test_user,0,10000,60)
    row=charge(car,test_user,1,10100,10,partial=True);setattr(row,bad_field,bad_value)
    charge(car,test_user,2,10200,20);db.session.commit()
    assert car.get_average_charging_consumption() is None


def test_reset_does_not_invent_driving_distance(app,test_user,car):
    charge(car,test_user,0,10000,60)
    charge(car,test_user,1,100,20)
    end=charge(car,test_user,2,200,10);db.session.commit()
    assert car.get_average_charging_consumption()==10 and end.get_consumption()==10


def test_miles_and_hours_use_same_completed_spans(app,test_user,car):
    car.odometer_unit='mi'
    charge(car,test_user,0,10000,60)
    end=charge(car,test_user,1,10500,40);db.session.commit()
    assert car.get_average_charging_consumption()==8
    assert end.get_consumption('km')==pytest.approx(40/(500*1.609344)*100)
    car.tracking_unit='hours';db.session.commit()
    assert car.get_average_charging_consumption('km')==8


def test_flags_api_omission_validation_and_patch(client,api_headers,test_user,car):
    url=f'/api/v1/vehicles/{car.id}/charging'
    old=client.post(url,headers=api_headers,json={'date':'2026-01-01','kwh_added':30})
    assert old.status_code==201
    assert old.json['is_partial'] is False and old.json['is_missed'] is False
    created=client.post(url,headers=api_headers,json={'date':'2026-01-02','kwh_added':10,'is_partial':True,'is_missed':True})
    assert created.status_code==201
    row_url=f"/api/v1/charging/{created.json['id']}"
    patched=client.patch(row_url,headers=api_headers,json={'notes':'Keep flags'})
    assert patched.json['is_partial'] is True and patched.json['is_missed'] is True
    bad=client.patch(row_url,headers=api_headers,json={'notes':'Must not save','is_partial':'false'})
    assert bad.status_code==400
    row=db.session.get(ChargingSession,created.json['id'])
    assert row.notes=='Keep flags' and row.is_partial
    assert client.patch(row_url,headers=api_headers,json={'is_partial':False}).json['is_partial'] is False
    assert client.post(url,headers=api_headers,json={'date':'2026-01-03','is_missed':None}).status_code==400


def test_flags_web_edit_preserves_legacy_and_clears_explicitly(auth_client,test_user,car):
    row=charge(car,test_user,0,10000,20,partial=True,missed=True);db.session.commit()
    url=f'/charging/{row.id}/edit'
    assert auth_client.get(url).status_code==200
    values={'date':'2026-01-01','odometer':'10000','kwh_added':'20'}
    assert auth_client.post(url,data=values).status_code==302
    assert row.is_partial and row.is_missed
    assert auth_client.post(url,data={**values,'charge_flags_present':'1'}).status_code==302
    assert not row.is_partial and not row.is_missed


def test_flags_export_restore_and_legacy_merge(auth_client,test_user,admin_user,car):
    from app.services.backup_restore import restore_backup
    from app.routes.api import create_record
    row=charge(car,test_user,0,10000,20,partial=True,missed=True);db.session.commit()
    import csv,io,json,zipfile
    with zipfile.ZipFile(io.BytesIO(auth_client.get('/api/export/csv').data)) as archive:
        csv_row=next(csv.DictReader(io.StringIO(archive.read('charging_sessions.csv').decode())))
        assert csv_row['is_partial']=='True' and csv_row['is_missed']=='True'
    data=auth_client.get('/api/export/json').json
    exported=data['vehicles'][0]['charging_sessions'][0]
    assert exported['is_partial'] is True and exported['is_missed'] is True
    restore_backup(data,admin_user)
    restored=Vehicle.query.filter_by(owner_id=admin_user.id,name=car.name).one().charging_sessions.one()
    assert restored.is_partial and restored.is_missed and restored.kwh_added==20
    exported.pop('is_partial');exported.pop('is_missed')
    restore_backup(data,admin_user)
    assert restored.vehicle.charging_sessions.count()==1 and restored.is_partial and restored.is_missed
    # CSV parser accepts both new flags, and omission stays compatible.
    parsed=create_record('charging_sessions',{'date':'2026-02-01','is_partial':'true','is_missed':'yes'},car.id,test_user.id,'%Y-%m-%d')
    assert parsed.is_partial and parsed.is_missed


def test_backwards_partial_reading_excludes_affected_span(app,test_user,car):
    charge(car,test_user,0,10000,60)
    charge(car,test_user,1,9900,10,partial=True)
    interrupted=charge(car,test_user,2,10200,20)
    end=charge(car,test_user,3,10400,20);db.session.commit()
    assert interrupted.get_consumption() is None
    assert end.get_consumption()==10


def test_same_day_recorded_times_expose_backwards_reading(app,test_user,car):
    from datetime import time
    charge(car,test_user,0,1000,60)
    partial=charge(car,test_user,1,1100,10,partial=True)
    partial.start_time=time(9)
    backwards=charge(car,test_user,1,1050,20)
    backwards.start_time=time(10)
    recovered=charge(car,test_user,2,1200,20);db.session.commit()
    assert backwards.get_consumption() is None
    assert recovered.get_consumption()==pytest.approx(20/150*100)
    assert car.get_charging_consumption_by_id()=={recovered.id:pytest.approx(20/150*100)}


def test_same_day_date_only_records_keep_odometer_fallback(app,test_user,car):
    charge(car,test_user,0,1000,60)
    end=charge(car,test_user,1,1200,20)
    charge(car,test_user,1,1100,10,partial=True);db.session.commit()
    assert end.get_consumption()==15


@pytest.mark.parametrize('tied_times',[False,True])
def test_mixed_or_tied_same_day_times_exclude_ambiguous_intervals(app,test_user,car,tied_times):
    from datetime import time
    charge(car,test_user,0,1000,60)
    partial=charge(car,test_user,1,1100,10,partial=True);partial.start_time=time(9)
    unknown=charge(car,test_user,1,1200,20)
    if tied_times:unknown.start_time=time(9)
    touching=charge(car,test_user,2,1300,20)
    good=charge(car,test_user,3,1500,20);db.session.commit()
    assert unknown.get_consumption() is None and touching.get_consumption() is None
    assert good.get_consumption()==10
