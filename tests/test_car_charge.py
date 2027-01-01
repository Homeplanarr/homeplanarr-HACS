"""A car's battery level and range sent to its Homeplanarr vehicle."""

from datetime import timedelta

from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

from custom_components.homeplanarr.api import HomeplanarrError
from custom_components.homeplanarr.const import (
    CONF_CAR_BATTERY_ENTITIES,
    CONF_CAR_RANGE_ENTITIES,
    CONF_ENERGY_INTERVAL,
    CONF_ODOMETER_ENTITIES,
    CONF_ODOMETERS,
)

from .test_init import _setup

BATTERY = "sensor.ex30_battery"
RANGE = "sensor.ex30_range"
ODO = "sensor.ex30_odometer"
OPTIONS = {
    CONF_CAR_BATTERY_ENTITIES: [BATTERY],
    CONF_CAR_RANGE_ENTITIES: [RANGE],
    CONF_ODOMETERS: {BATTERY: "7", RANGE: "7"},
}


def _states(hass: HomeAssistant, battery: str, distance: str, unit: str = "km") -> None:
    hass.states.async_set(BATTERY, battery, {"unit_of_measurement": "%"})
    hass.states.async_set(RANGE, distance, {"unit_of_measurement": unit})


async def _at(hass: HomeAssistant, freezer: FrozenDateTimeFactory, when: str) -> None:
    freezer.move_to(f"2026-10-25 {when}+00:00")
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


async def test_sent_at_start_when_changed_and_every_hour(
    hass: HomeAssistant, api, freezer: FrozenDateTimeFactory
) -> None:
    freezer.move_to("2026-10-25 18:20:00+00:00")
    _states(hass, "72", "310")
    await _setup(hass, OPTIONS)
    freezer.tick(timedelta(seconds=61))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    first = [{"vehicle_id": 7, "battery": 72.0, "range": 310.0, "unit": "km"}]
    api.charge.assert_called_once_with(first)
    api.odometer.assert_not_called()

    await _at(hass, freezer, "18:30:25")
    assert api.charge.call_count == 1  # nothing new
    _states(hass, "70", "301")
    await _at(hass, freezer, "18:45:25")
    assert api.charge.call_args.args[0] == [
        {"vehicle_id": 7, "battery": 70.0, "range": 301.0, "unit": "km"}
    ]
    await _at(hass, freezer, "19:00:25")
    assert api.charge.call_count == 3  # the hour is always sent


async def test_miles_and_missing_values(
    hass: HomeAssistant, api, freezer: FrozenDateTimeFactory
) -> None:
    freezer.move_to("2026-10-25 18:20:00+00:00")
    _states(hass, "unavailable", "100", "mi")
    await _setup(hass, OPTIONS)
    await _at(hass, freezer, "18:30:25")
    assert api.charge.call_args.args[0] == [{"vehicle_id": 7, "range": 160.9, "unit": "km"}]
    _states(hass, "unknown", "unavailable")
    calls = api.charge.call_count
    await _at(hass, freezer, "19:00:25")
    assert api.charge.call_count == calls


async def test_refused_is_not_an_error(
    hass: HomeAssistant, api, freezer: FrozenDateTimeFactory
) -> None:
    """A Homeplanarr that does not take it yet: try again every hour, not every quarter."""
    freezer.move_to("2026-10-25 18:10:00+00:00")
    api.charge.side_effect = HomeplanarrError("404")
    _states(hass, "72", "310")
    await _setup(hass, OPTIONS)
    await _at(hass, freezer, "18:15:25")
    tries = api.charge.call_count
    assert tries >= 1
    await _at(hass, freezer, "18:45:25")
    assert api.charge.call_count == tries
    await _at(hass, freezer, "19:00:25")
    assert api.charge.call_count == tries + 1


async def test_sensors_on_one_device_are_paired_together(hass: HomeAssistant, api) -> None:
    entry = await _setup(hass, {CONF_ODOMETER_ENTITIES: [ODO], CONF_ODOMETERS: {ODO: "8"}})
    car = MockConfigEntry(domain="volvo")
    car.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=car.entry_id, identifiers={("volvo", "ex30")}
    )
    for entity_id in (ODO, BATTERY, RANGE):
        er.async_get(hass).async_get_or_create(
            "sensor", "volvo", entity_id, suggested_object_id=entity_id.split(".")[1],
            device_id=device.id, config_entry=car,
        )
    other = "sensor.other_car_battery"  # a helper, on no device
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            CONF_ENERGY_INTERVAL: "15",
            CONF_ODOMETER_ENTITIES: [ODO],
            CONF_CAR_BATTERY_ENTITIES: [BATTERY, other],
            CONF_CAR_RANGE_ENTITIES: [RANGE],
        },
    )
    assert result["step_id"] == "vehicles"
    # one picker for the three sensors, already on the vehicle the odometer had
    fields = {str(k): k.default() for k in result["data_schema"].schema}
    assert fields == {ODO: "8", other: "7"}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {ODO: "8", other: "7"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_ODOMETERS] == {ODO: "8", BATTERY: "8", RANGE: "8", other: "7"}


async def test_the_odometer_is_not_the_range(hass: HomeAssistant, api) -> None:
    entry = await _setup(hass, {})
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            CONF_ENERGY_INTERVAL: "15",
            CONF_ODOMETER_ENTITIES: [ODO],
            CONF_CAR_RANGE_ENTITIES: [ODO],
        },
    )
    assert result["errors"] == {CONF_CAR_RANGE_ENTITIES: "range_is_odometer"}


async def test_no_vehicles_yet(hass: HomeAssistant, api) -> None:
    api.vehicles.return_value = []
    entry = await _setup(hass, {})
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_ENERGY_INTERVAL: "15", CONF_CAR_BATTERY_ENTITIES: [BATTERY]}
    )
    assert result["errors"] == {CONF_CAR_BATTERY_ENTITIES: "no_vehicles"}
