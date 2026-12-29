"""Tests des TreeDecider-Kerns (SOURCE OF TRUTH; Vendor-Kopie: cosmergon-pet).

S298-Rueck-Sync: Testsatz aus dem Pet-Vendor uebernommen (Tree-pure Teile;
Loop-/Backoff-/run_pet-Tests leben beim Pet, weil tree_loop dort wohnt).

Verifies:
  - TreeDecider produces an action from a minimal GameState
  - Personas pick different first-actions on the same state
  - tree_decision_loop calls agent.act when given a non-wait action
  - Mutual-exclusion check at run_pet level (llm_provider XOR tree_decider)
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from cosmergon_decider_tree.decider import VALID_ACTIONS, TreeDecider


def _make_state(
    *,
    persona: str = "scientist",
    energy: float = 10_000,
    fields: list[Any] | None = None,
    cubes: list[Any] | None = None,
    available_actions: dict[str, dict[str, Any]] | None = None,
    compass: str | None = None,
) -> Any:
    """Lightweight GameState surrogate — duck-typed for the tree's getattr-paths."""
    return SimpleNamespace(
        persona_type=persona,
        energy=energy,
        fields=fields or [],
        universe_cubes=cubes or [],
        available_actions=available_actions or {},
        world_briefing=SimpleNamespace(
            market=SimpleNamespace(buyable=[]),
            contract_targets=[],
        ),
        compass_preset=compass,
    )


def _comet_hand_lage(**overrides: Any) -> dict[str, dict[str, Any]]:
    """Die ECHTEN Server-Fakten des S308-Live-Falls (24.08., v1.64.150):
    feldlos, solvent, Marauder recovery, 0 Bomben, reichstes Loot-Feld
    belegt, market_list verfuegbar — und kein freier Bauplatz."""
    fakten: dict[str, dict[str, Any]] = {
        "start_mission": {
            "available": True,
            "marauder_state": "recovery",
            "mega_bombs": 0,
            "richest_loot_field": {
                "field_id": "a7cb9d65-b959-48bc-a2f6-76b073f57dc8",
                "bomb_boxes": 14,
            },
        },
        "market_list": {
            "available": True,
            "sellable_energy": 365.95,
            "sellable_items": {},
        },
        "create_field": {"can_afford": True, "next_cost": 500.0, "available": False},
    }
    fakten.update(overrides)
    return fakten


@pytest.mark.asyncio
async def test_solventer_feldloser_nimmt_die_kette() -> None:
    """S308 Comet-hand-Repro — rot gegen v2.2.3.

    Der 0.9-Sonderfall hing an ``kind == "energy_at_least"`` (Subsistenz).
    Ein SOLVENTER Feldloser (scientist, Guthaben 11.449 >> Schwelle 2.000,
    Ziel ``field_count_at_least``) bekam fuer start_mission 0.0 und verlor
    0.20:0.15 gegen market_list (explore-Kompass) — minuetliches Listing
    statt Rueckkehr ins Spiel. Feldlos + Fakten muss die Kette gewinnen.
    """
    state = _make_state(
        energy=11_449,
        fields=[],
        cubes=[],  # volle Welt: kein Bauplatz
        available_actions=_comet_hand_lage(),
        compass="explore",
    )
    action, params = await TreeDecider().decide(state)
    assert action == "start_mission"
    assert params["params"]["mission_type"] == "gather_spores"


@pytest.mark.asyncio
async def test_freier_slot_schlaegt_erobern_trotz_kette() -> None:
    """Ueberkorrektur-Waechter: die Founder-Ordnung (S307, 0.9 < create_field)
    bleibt. Ist ein Bauplatz frei UND bezahlbar, schweigt der
    Ketten-Sonderfall strukturell — create_field gewinnt, obwohl die
    Landweg-Fakten vollstaendig vorliegen."""
    cube = SimpleNamespace(id="11111111-1111-1111-1111-111111111111")
    state = _make_state(
        energy=11_449,
        fields=[],
        cubes=[cube],  # freier Bauplatz
        # v2.3.2: der Server meldet den freien Platz auch (available =
        # can_afford UND Slot frei) — die Lage-Fixture sagt "kein Bauplatz".
        available_actions=_comet_hand_lage(
            create_field={"can_afford": True, "next_cost": 500.0, "available": True}
        ),
        compass="explore",
    )
    action, params = await TreeDecider().decide(state)
    assert action == "create_field"
    assert params["cube_id"] == str(cube.id)


@pytest.mark.asyncio
async def test_decider_returns_valid_action() -> None:
    state = _make_state()
    decider = TreeDecider()
    action, params = await decider.decide(state)
    assert action in VALID_ACTIONS
    assert isinstance(params, dict)


@pytest.mark.asyncio
async def test_decider_critical_energy_waits() -> None:
    state = _make_state(energy=10)  # below CRITICAL_ENERGY (100)
    decider = TreeDecider()
    action, _ = await decider.decide(state)
    assert action == "wait"


@pytest.mark.asyncio
async def test_decider_zero_fields_can_afford_creates_field() -> None:
    cube = SimpleNamespace(id="11111111-1111-1111-1111-111111111111")
    state = _make_state(
        energy=10_000,
        fields=[],
        cubes=[cube],
        available_actions={"create_field": {"can_afford": True}},
    )
    decider = TreeDecider()
    action, params = await decider.decide(state)
    assert action == "create_field"
    assert params["cube_id"] == str(cube.id)


@pytest.mark.asyncio
async def test_decider_unknown_persona_falls_back_to_scientist() -> None:
    state = _make_state(persona="some-future-persona", energy=10_000)
    decider = TreeDecider()
    action, _ = await decider.decide(state)
    assert action in VALID_ACTIONS  # scientist tree → always-valid action


def _ml_actions(
    *,
    available: bool,
    energy: float = 0.0,
    items: dict | None = None,
    open_energy: int | None = None,
) -> dict[str, dict[str, Any]]:
    ml: dict[str, Any] = {
        "available": available,
        "sellable_energy": energy,
        "sellable_items": items or {},
    }
    if open_energy is not None:
        ml["open_energy_listings"] = open_energy
    return {"market_list": ml}


@pytest.mark.asyncio
async def test_market_list_respektiert_server_nein() -> None:
    """Server sagt available=false (kein Ueberschuss, kein Inventar) —
    der Baum darf market_list NICHT waehlen (v2.0.2 tat es: energy>=1500)."""
    from cosmergon_decider_tree.decider import is_valid

    state = _make_state(energy=9_953, available_actions=_ml_actions(available=False))
    assert is_valid(state, "market_list") is False
    action, _ = await TreeDecider().decide(state)
    assert action != "market_list"


def test_market_list_energie_bei_ueberschuss() -> None:
    """Server meldet verkaeufliche Energie → klassisches Energie-Listing."""
    from cosmergon_decider_tree.decider import _market_list_plan

    state = _make_state(
        energy=20_000,
        available_actions=_ml_actions(available=True, energy=2_500),
    )
    plan = _market_list_plan(state)
    # 2.3.5: kein eigener Preis fuer Energie — der Server setzt ihn aus der Menge.
    assert plan == {}


def test_market_list_item_mit_marktreferenz() -> None:
    """Kein Ueberschuss, aber gedecktes Inventar: 1 Item zu 95 % des
    billigsten aktiven Listings desselben Typs.

    2.3.8 (cos20 #504 L5): verkauft wird nur noch in der Subsistenz — die Energie steht deshalb
    unter der Schwelle (scientist ohne Feld: 2.000). ~~9.953~~ lag darueber.
    """
    from cosmergon_decider_tree.decider import _market_list_plan

    state = _make_state(
        energy=1_200,
        available_actions=_ml_actions(available=True, items={"mega_bomb": 7}),
    )
    state.world_briefing.market.buyable = [
        SimpleNamespace(item_type="mega_bomb", price_energy=100_000.0),
        SimpleNamespace(item_type="mega_bomb", price_energy=120_000.0),
    ]
    plan = _market_list_plan(state)
    assert plan == {
        "item_type": "mega_bomb",
        "item_data": {"count": 1},
        "price_energy": 95_000,
    }


def test_market_list_item_ohne_referenzpreis_wird_nicht_gelistet() -> None:
    """Ohne Vergleichspreis am Markt wird nicht geraten — kein Listing."""
    from cosmergon_decider_tree.decider import _market_list_plan

    state = _make_state(
        energy=9_953,
        available_actions=_ml_actions(available=True, items={"bus_ticket_x": 1}),
    )
    assert _market_list_plan(state) is None


def test_market_list_alter_server_fallback() -> None:
    """Backend ohne sellable_*-Schluessel: altes Verhalten (Schwelle 1500)."""
    from cosmergon_decider_tree.decider import _market_list_plan

    state = _make_state(energy=9_953, available_actions={})
    assert _market_list_plan(state) == {"price_energy": 450}


def test_start_mission_ohne_selbstbelohnung_und_ohne_none_ids() -> None:
    """reward_energy muss 0 sein (S278-Tor) und params duerfen keine
    None-UUIDs tragen; feldlos + cubelos ⇒ kein Kandidat."""
    from cosmergon_decider_tree.decider import is_valid, resolve_action_params

    mit_feld = _make_state(fields=[SimpleNamespace(id="33333333-3333-3333-3333-333333333333")])
    # v2.2.2: Draht-Form — mission_type/reward_energy reisen IM params-Sub-Dict
    # (ActionRequest kennt sie nicht flach; Pydantic verwarf sie still -> 422).
    aussen = resolve_action_params(mit_feld, "start_mission", "warrior")
    assert set(aussen.keys()) == {"params"}
    inner = aussen["params"]
    assert inner["reward_energy"] == 0
    assert inner["params"]["field_id"] == "33333333-3333-3333-3333-333333333333"

    feldlos = _make_state(fields=[], cubes=[])
    assert resolve_action_params(feldlos, "start_mission", "warrior") == {}
    assert is_valid(feldlos, "start_mission") is False


@pytest.mark.asyncio
async def test_decide_respektiert_blocked() -> None:
    """Eine gesperrte Aktion wird nicht gewaehlt — der Baum nimmt die
    naechstbeste statt zu haemmern."""
    field = SimpleNamespace(
        id="44444444-4444-4444-4444-444444444444",
        active_cell_count=5,
        entity_tier=1,
        reife_score=0,
        entity_type="still_life",
    )
    state = _make_state(energy=10_000, fields=[field])
    decider = TreeDecider()
    frei, _ = await decider.decide(state)
    geblockt, _ = await decider.decide(state, blocked=frozenset({frei}))
    assert geblockt != frei


def test_market_list_item_mit_server_referenzpreis() -> None:
    """Backend >= v1.64.31 liefert reference_prices — die gewinnen gegen das
    Briefing (das nur die 20 billigsten Listings traegt und mega_bomb nie).

    2.3.8: Energie unter der Subsistenz-Schwelle, siehe ``test_market_list_item_mit_marktreferenz``.
    """
    from cosmergon_decider_tree.decider import _market_list_plan

    actions = _ml_actions(available=True, items={"mega_bomb": 7})
    actions["market_list"]["reference_prices"] = {"mega_bomb": 100_000.0}
    state = _make_state(energy=1_200, available_actions=actions)
    # Briefing bewusst leer — der Serverpreis muss reichen.
    plan = _market_list_plan(state)
    assert plan == {
        "item_type": "mega_bomb",
        "item_data": {"count": 1},
        "price_energy": 95_000,
    }


def test_propose_contract_nur_backend_typen_mit_pflicht_terms() -> None:
    """Jede Persona sendet einen Vertragstyp, den das Backend kennt, mit
    vollstaendigen Pflicht-Terms.

    S298: der Baum erfand "research_agreement" (existiert im Backend nicht,
    validate_terms -> "Unknown contract type" -> HTTP 400) und sandte
    trade_agreement ohne den Pflicht-Term fee_discount_pct (dieselbe 400).
    Referenz abgeschrieben aus dem Backend (models/contract.py:CONTRACT_TYPES,
    Free-Tier-Teilmenge agent_game.py:_FREE_CONTRACT_TYPES) — der Pet ist ein
    free-Agent und darf nur diese Typen proponieren.
    """
    from cosmergon_decider_tree.decider import resolve_action_params

    free_types_required_terms = {
        "non_aggression": {"duration"},
        "trade_agreement": {"fee_discount_pct", "duration"},
    }
    target = SimpleNamespace(player_id="55555555-5555-5555-5555-555555555555")
    personas = [
        "scientist",
        "trader",
        "warrior",
        "diplomat",
        "farmer",
        "expansionist",
        "some-future-persona",
    ]
    for persona in personas:
        state = _make_state(persona=persona)
        state.world_briefing.contract_targets = [target]
        params = resolve_action_params(state, "propose_contract", persona)
        ctype = params["contract_type"]
        assert ctype in free_types_required_terms, (
            f"{persona}: '{ctype}' ist kein free-tier-proponierbarer Backend-Typ"
        )
        missing = free_types_required_terms[ctype] - set(params["terms"])
        assert not missing, f"{persona}/{ctype}: fehlende Pflicht-Terms {missing}"
        assert params["to_player_id"] == "55555555-5555-5555-5555-555555555555"


def test_propose_from_template_params_genestet_und_free_tier() -> None:
    """template_id/mode/slots muessen im params-Sub-Dict reisen (das SDK legt
    act()-kwargs flach in den Body, ActionRequest kennt sie nicht -> 422),
    und nur Free-Tier-Templates T07/T08 (T09/T06 rendern zu alliance/tribute,
    die 402-Klasse des direkten propose_contract-Wegs). S298 am Live-Fall
    Comet-hand: 3x 422 direkt nach dem v2.1.1-Deploy."""
    from cosmergon_decider_tree.decider import resolve_action_params

    required_slots = {
        "T08_NON_AGGRESSION": {"partner_id", "duration"},
        "T07_TRADE_AGREEMENT": {"partner_id", "fee_discount_pct", "duration"},
    }
    target = SimpleNamespace(player_id="66666666-6666-6666-6666-666666666666")
    for persona in ["scientist", "trader", "warrior", "diplomat", "farmer", "expansionist"]:
        state = _make_state(persona=persona)
        state.world_briefing.contract_targets = [target]
        out = resolve_action_params(state, "propose_from_template", persona)
        assert set(out) == {"params", "escrow_amount"}, f"{persona}: {set(out)}"
        inner = out["params"]
        tid = inner["template_id"]
        assert tid in required_slots, f"{persona}: {tid} ist kein Free-Tier-Template"
        missing = required_slots[tid] - set(inner["slots"])
        assert not missing, f"{persona}/{tid}: fehlende Slots {missing}"
        assert inner["mode"] == "targeted"


# --- v2.3.1 Kaufabsicht (S308, Live-Fall Socket-hand) ------------------------


def _preset_listing(price: float = 10.0) -> Any:
    return SimpleNamespace(listing_id="p1", item_type="preset", price_energy=price)


def _bomben_listing(price: float = 900.0) -> Any:
    return SimpleNamespace(listing_id="b1", item_type="mega_bomb", price_energy=price)


def test_voller_vorrat_kein_kauf_karussell_repro() -> None:
    """Der Socket-hand-Repro: diplomat, eigenes Feld, VOLLE Saat-Kammer,
    billiges Haus-Preset — gegen v2.3.0 war das ein garantierter Kauf
    (203 in 24 h). Mit Server-Faktum preset_stock >= 3 endet der Treadmill."""
    from cosmergon_decider_tree.decider import is_valid, resolve_action_params

    state = _make_state(
        persona="diplomat",
        fields=[SimpleNamespace(id="f1", entity_tier=1)],
        available_actions={"market_buy": {"preset_stock": 5}},
    )
    state.world_briefing.market.buyable = [_preset_listing()]
    assert is_valid(state, "market_buy") is False
    assert resolve_action_params(state, "market_buy", "diplomat") == {}


def test_leere_kammer_kauft_preset_nach() -> None:
    from cosmergon_decider_tree.decider import is_valid, resolve_action_params

    state = _make_state(
        persona="diplomat",
        fields=[SimpleNamespace(id="f1", entity_tier=1)],
        available_actions={"market_buy": {"preset_stock": 0}},
    )
    state.world_briefing.market.buyable = [_preset_listing()]
    assert is_valid(state, "market_buy") is True
    assert resolve_action_params(state, "market_buy", "diplomat")["listing_id"] == "p1"


@pytest.mark.parametrize(
    ("bomben", "gemeinsam", "art", "feld"),
    [
        (3, None, "capture_field", "z1"),
        (3, "g1", "capture_field", "z1"),
        (0, "g1", "capture_field", "g1"),
        (0, None, "gather_spores", "l1"),
    ],
)
def test_feldloser_erobert_statt_nur_zu_oeffnen(
    bomben: int, gemeinsam: str | None, art: str, feld: str
) -> None:
    """cos20 #1238: Comet-hand oeffnete 19 Felder und eroberte keines, weil nach
    ``siege_field`` nichts mehr folgt. Ohne Bomben geht es zum gemeinsamen Angriff."""
    from cosmergon_decider_tree.decider import resolve_action_params

    state = _make_state(
        fields=[],
        available_actions={
            "start_mission": {"mega_bombs": bomben, "richest_loot_field": {"field_id": "l1"}},
            "claim_field": {
                "targets": [{"field_id": "z1"}],
                "joint_attack": gemeinsam and {"field_id": gemeinsam, "attackers": 58},
            },
        },
    )
    zug = resolve_action_params(state, "start_mission", "warrior")["params"]
    assert zug["mission_type"] == art
    params = zug["params"]
    assert params.get("target_field_id", params.get("field_id")) == feld
    if art == "capture_field":
        assert {"deadline_ticks", "lump_sum_reward"} <= params.keys()


def test_feldloser_mit_zielen_kauft_bomben() -> None:
    """Die Absicht ersetzt den statischen Typ-Filter: ein feldloser diplomat
    DARF die mega_bomb kaufen, wenn die Eroberungs-Kette sie braucht
    (Ziele sichtbar, Arsenal < 3) — der Kauf beschleunigt das Sammeln."""
    from cosmergon_decider_tree.decider import is_valid, resolve_action_params

    state = _make_state(
        persona="diplomat",
        energy=50_000,
        available_actions={
            "market_buy": {"preset_stock": 0},
            "start_mission": {"mega_bombs": 1},
            "claim_field": {"targets": [{"field_id": "z1"}]},
        },
    )
    state.world_briefing.market.buyable = [_bomben_listing()]
    assert is_valid(state, "market_buy") is True
    assert resolve_action_params(state, "market_buy", "diplomat")["listing_id"] == "b1"


def test_volles_arsenal_kauft_keine_bomben() -> None:
    from cosmergon_decider_tree.decider import is_valid

    state = _make_state(
        persona="diplomat",
        energy=50_000,
        available_actions={
            "market_buy": {"preset_stock": 0},
            "start_mission": {"mega_bombs": 3},
            "claim_field": {"targets": [{"field_id": "z1"}]},
        },
    )
    state.world_briefing.market.buyable = [_bomben_listing()]
    # Feldlos ohne eigenes Feld: preset-Absicht entfaellt (kein Feld),
    # Bomben-Absicht entfaellt (Arsenal voll) -> kein Kauf.
    assert is_valid(state, "market_buy") is False


def test_ohne_server_faktum_bleibt_legacy_verhalten() -> None:
    """Aelterer Server (kein market_buy.preset_stock): der Legacy-Typ-Filter
    traegt weiter — diplomat darf preset kaufen wie in v2.3.0 (durchlaessig,
    Muster marauder_state)."""
    from cosmergon_decider_tree.decider import is_valid

    state = _make_state(
        persona="diplomat",
        fields=[SimpleNamespace(id="f1", entity_tier=1)],
        available_actions={},
    )
    state.world_briefing.market.buyable = [_preset_listing()]
    assert is_valid(state, "market_buy") is True


def test_delta_folgt_demselben_kern() -> None:
    """Gate an einem von zwei Eingaengen ist keines: auch der Score-Delta
    sieht bei voller Kammer KEINEN Kauf (kein Geister-Delta fuer eine
    Aktion, die der Resolver verweigert)."""
    from cosmergon_decider_tree.decider import _predict_delta

    state = _make_state(
        persona="diplomat",
        fields=[SimpleNamespace(id="f1", entity_tier=1)],
        available_actions={"market_buy": {"preset_stock": 5}},
    )
    state.world_briefing.market.buyable = [_preset_listing()]
    assert _predict_delta(state, "market_buy", {}) == {}


# --- v2.3.2 Server-Faktum ``available`` (cosmergon#405, Live-Fall Socket-hand) --


@pytest.mark.asyncio
async def test_laufende_mission_bei_koerper_in_recovery_kein_start() -> None:
    """#405-Repro — rot gegen v2.3.1. Socket-hand 27.09. 19:36Z: Mission
    laeuft, Koerper steht in ``recovery``, der Server sagt
    ``available: false``. Die Nachbildung ``marauder_state != "recovery"``
    liess den Start durch (6 x 409 in 2 h)."""
    from cosmergon_decider_tree.decider import is_valid

    fakten = _comet_hand_lage()
    fakten["start_mission"]["available"] = False
    state = _make_state(energy=11_449, available_actions=fakten, compass="explore")

    assert is_valid(state, "start_mission") is False
    action, _ = await TreeDecider().decide(state)
    assert action != "start_mission"


def test_ohne_available_bleibt_start_durchlaessig() -> None:
    """Aelterer Server ohne ``available``: keine Sperre aus dem Fehlen."""
    from cosmergon_decider_tree.decider import is_valid

    fakten = _comet_hand_lage()
    del fakten["start_mission"]["available"]
    state = _make_state(energy=11_449, available_actions=fakten)
    assert is_valid(state, "start_mission") is True


# --- Kompass: jedes Server-Preset hat einen Bias (cosmergon#451) -----------------------


def _server_compass_presets() -> list[str] | None:
    """Die Preset-Namen aus ``backend/app/core/compass.py``, falls die Quelle im Checkout liegt."""
    import ast
    from pathlib import Path

    for parent in Path(__file__).resolve().parents:
        quelle = parent / "backend" / "app" / "core" / "compass.py"
        if quelle.exists():
            baum = ast.parse(quelle.read_text(encoding="utf-8"))
            for knoten in ast.walk(baum):
                ziel = getattr(knoten, "targets", [getattr(knoten, "target", None)])[0]
                if getattr(ziel, "id", "") == "COMPASS_PRESETS" and isinstance(
                    knoten.value, ast.Dict
                ):
                    return [k.value for k in knoten.value.keys if isinstance(k, ast.Constant)]
    return None


def test_jedes_server_preset_hat_einen_kompass_bias() -> None:
    """Ein Preset, das der Server setzt und der Tree nicht kennt, verpufft still."""
    from cosmergon_decider_tree.persona_profiles import COMPASS_BIAS

    presets = _server_compass_presets()
    if presets is None:
        pytest.skip("Server-Quelle nicht im Checkout (oeffentliches Repo)")
    fehlend = sorted(set(presets) - set(COMPASS_BIAS))
    assert fehlend == [], f"Server-Presets ohne Kompass-Bias: {fehlend}"


def test_market_list_legt_keine_energie_nach_solange_ein_angebot_offen_ist() -> None:
    """2.3.6 (cos20 #491): ein offenes eigenes Energie-Angebot ⇒ kein weiteres.

    Gegenprobe gegen 2.3.5: dort kam ``{}`` (Energie-Listing) zurueck — rot.
    """
    from cosmergon_decider_tree.decider import _market_list_plan, is_valid

    state = _make_state(
        energy=20_000,
        available_actions=_ml_actions(available=True, energy=2_500, open_energy=1),
    )
    assert _market_list_plan(state) is None
    assert is_valid(state, "market_list") is False


def test_market_list_ohne_offenes_angebot_wie_bisher() -> None:
    """0 offene Angebote oder ein aelterer Server ohne Schluessel: Energie wie in 2.3.5."""
    from cosmergon_decider_tree.decider import _market_list_plan

    for offen in (0, None):
        state = _make_state(
            energy=20_000,
            available_actions=_ml_actions(available=True, energy=2_500, open_energy=offen),
        )
        assert _market_list_plan(state) == {}


@pytest.mark.asyncio
async def test_offenes_energie_angebot_faellt_nicht_auf_die_bombe_durch() -> None:
    """2.3.7 (cos20 #491, Panel Angebotsgrenze A3): Root-storms Lage vom 16.10. 08:4xZ.

    scientist, 8 Felder, 153.083 verkaufbare Energie, ein Energie-Angebot offen, dazu eine
    frisch geholte Bombe. 2.3.6 fiel in den Gegenstands-Zweig und listete die Bombe der
    Turnier-Kette (unter explore/cooperate/trade am Geraet nachgerechnet). Jetzt kein
    Markt-Zug, und der Baum waehlt etwas anderes. Gegenprobe gegen 2.3.6: rot.
    """
    from cosmergon_decider_tree.decider import _market_list_plan, is_valid

    actions = _ml_actions(available=True, energy=153_083, items={"mega_bomb": 1}, open_energy=1)
    actions["market_list"]["reference_prices"] = {"mega_bomb": 1_000}
    felder = [
        SimpleNamespace(id=f"00000000-0000-0000-0000-00000000000{i}", active_cell_count=40)
        for i in range(8)
    ]
    for kompass in ("explore", "cooperate", "trade", "attack", "autonomous"):
        state = _make_state(
            energy=622_333, fields=felder, available_actions=actions, compass=kompass
        )
        assert _market_list_plan(state) is None
        assert is_valid(state, "market_list") is False
        action, _ = await TreeDecider().decide(state)
        assert action != "market_list", kompass


def test_inventar_bleibt_der_ausweg_ohne_verkaufbare_energie() -> None:
    """S297 bleibt: ohne verkaufbare Energie geht gedecktes Inventar, auch mit Altangebot."""
    from cosmergon_decider_tree.decider import _market_list_plan

    actions = _ml_actions(available=True, energy=0, items={"mega_bomb": 2}, open_energy=1)
    actions["market_list"]["reference_prices"] = {"mega_bomb": 1_000}
    state = _make_state(energy=1_200, available_actions=actions)
    plan = _market_list_plan(state)
    assert plan is not None and plan.get("item_type") == "mega_bomb"


@pytest.mark.asyncio
async def test_ausserhalb_der_subsistenz_bleibt_die_bombe_im_inventar() -> None:
    """2.3.8 (cos20 #504 L5): die Gesamtenergie zaehlt die Bombe zum Hauspreis.

    Ein Verkauf zu 95 % des billigsten Angebots kostete 5 % ihres Werts. Ohne verkaufbare
    Energie, aber weit ueber der Subsistenz-Schwelle: kein Markt-Zug, der Baum waehlt etwas
    anderes. Gegenprobe gegen 2.3.7: dort listet er die Bombe.
    """
    from cosmergon_decider_tree.decider import _market_list_plan, is_valid

    actions = _ml_actions(available=True, energy=0, items={"mega_bomb": 1})
    actions["market_list"]["reference_prices"] = {"mega_bomb": 100_000}
    felder = [
        SimpleNamespace(id=f"00000000-0000-0000-0000-00000000000{i}", active_cell_count=40)
        for i in range(3)
    ]
    for kompass in ("explore", "cooperate", "trade", "attack", "autonomous"):
        state = _make_state(
            energy=60_000, fields=felder, available_actions=actions, compass=kompass
        )
        assert _market_list_plan(state) is None, kompass
        assert is_valid(state, "market_list") is False
        action, _ = await TreeDecider().decide(state)
        assert action != "market_list", kompass


def test_in_der_subsistenz_darf_die_bombe_gehen() -> None:
    """2.3.8: Ueberleben schlaegt den Rang — unter der Schwelle bleibt der Verkauf der Ausweg."""
    from cosmergon_decider_tree.decider import _market_list_plan

    actions = _ml_actions(available=True, energy=0, items={"mega_bomb": 1})
    actions["market_list"]["reference_prices"] = {"mega_bomb": 100_000}
    state = _make_state(energy=1_200, available_actions=actions)
    plan = _market_list_plan(state)
    assert plan is not None and plan["item_type"] == "mega_bomb"
    assert plan["price_energy"] == 95_000


def test_scientist_mit_feld_sammelt_statt_leer_zu_erkunden() -> None:
    """2.3.7 (cos20 #494): scientist mit Feld → gather_spores des eigenen Felds.

    Gegenprobe gegen 2.3.6: dort kam scout_terminal mit wealth_estimate ohne Zielspieler —
    der Server speichert dann `missing_player_id` (465 von 465 Auskuenften leer).
    """
    from cosmergon_decider_tree.decider import _resolve_start_mission

    feld = SimpleNamespace(id="22222222-2222-2222-2222-222222222222", active_cell_count=40)
    cube = SimpleNamespace(id="11111111-1111-1111-1111-111111111111")
    state = _make_state(persona="scientist", fields=[feld], cubes=[cube])
    state.reachable_cubes = [cube]

    draht = _resolve_start_mission(state, "scientist")["params"]  # Draht-Form, _mission_payload

    assert draht["mission_type"] == "gather_spores"
    assert draht["params"]["field_id"] == feld.id


@pytest.mark.asyncio
async def test_offener_vertrag_haelt_die_sperrliste_ein() -> None:
    """2.3.7 (cos20 #491): ``blocked`` gilt auch fuer Vertragszuege.

    Ein offener Vertrag ging vor der Sperrliste: hatte der Loop ``accept_contract`` gesperrt,
    weil der Server ihn wiederholt ablehnt, kam er trotzdem zurueck. Gegenprobe gegen den Stand
    vor dieser Zeile: rot.
    """
    state = _make_state(persona="scientist", energy=10_000)
    state.pending_contracts = [{"contract_type": "alliance", "contract_id": "c-1"}]
    action, _ = await TreeDecider().decide(state)
    assert action == "accept_contract"  # ohne Sperre: der Vertrag hat Vorrang
    action, _ = await TreeDecider().decide(state, blocked=frozenset({"accept_contract"}))
    assert action != "accept_contract"


# --- 2.3.9 (cos20 #529): Zustand nennt je Feld und je Vertrag, was jetzt gelingt ------------

_HAUPT = "11111111-1111-1111-1111-111111111111"
_ARENA = "22222222-2222-2222-2222-222222222222"


def _im_turnier(ready: list[str] | None) -> Any:
    """Root-storm 19.10.: ein Arena-Feld vorn, ein Hauptwelt-Feld; der Turnierkoerper ist
    beschaeftigt, ``available`` (Hauptkoerper) sagt trotzdem ja."""
    fakten: dict[str, Any] = {"available": True, "marauder_state": "recovery"}
    if ready is not None:
        fakten["ready_fields"] = ready
    return _make_state(
        persona="warrior",
        fields=[SimpleNamespace(id=_ARENA), SimpleNamespace(id=_HAUPT)],
        available_actions={"start_mission": fakten},
    )


def test_mission_geht_auf_das_bereite_feld() -> None:
    """Vorher ``fields[0]`` — das Arena-Feld, und der Start traf den beschaeftigten
    Turnierkoerper (38/38 Ablehnungen „on_mission“ im Turnier). Gegenprobe gegen 2.3.8: rot."""
    from cosmergon_decider_tree.decider import resolve_action_params

    zug = resolve_action_params(_im_turnier([_HAUPT]), "start_mission", "warrior")
    assert zug["params"]["params"]["field_id"] == _HAUPT


def test_ohne_bereites_feld_keine_mission() -> None:
    from cosmergon_decider_tree.decider import is_valid

    assert is_valid(_im_turnier([]), "start_mission") is False


def test_aelterer_server_ohne_ready_fields_bleibt_wie_bisher() -> None:
    from cosmergon_decider_tree.decider import resolve_action_params

    zug = resolve_action_params(_im_turnier(None), "start_mission", "warrior")
    assert zug["params"]["params"]["field_id"] == _ARENA


@pytest.mark.asyncio
async def test_nicht_annehmbarer_vertrag_wird_abgelehnt() -> None:
    """``acceptable: false`` (S253 Turniergrenze): ablehnen statt annehmen wollen
    (24/500 Zuege scheiterten so). Gegenprobe gegen 2.3.8: rot."""
    state = _make_state(persona="scientist", energy=10_000)
    state.pending_contracts = [
        {"contract_type": "alliance", "contract_id": "c-1", "acceptable": False,
         "why": "Contract crosses an active tournament boundary (S253)"}
    ]  # fmt: skip
    action, params = await TreeDecider().decide(state)
    assert (action, params) == ("reject_contract", {"contract_id": "c-1"})


def test_vorschlag_meidet_ziele_die_ablehnen_673() -> None:
    """cos20 #673: der Baum nahm targets[0] und schlug Kriegern Nichtangriff vor (Ablehnung
    garantiert, Ruf sinkt). Mit ``lehnt_ab`` waehlt er das erste Ziel, das annimmt; lehnen alle ab,
    schlaegt er nichts vor. Ohne das Feld (aeltere SDKs) bleibt es beim ersten Ziel."""
    from cosmergon_decider_tree.decider import resolve_action_params

    krieger = SimpleNamespace(player_id="k", lehnt_ab=("alliance", "non_aggression"))
    bauer = SimpleNamespace(player_id="b", lehnt_ab=("mercenary",))
    alt = SimpleNamespace(player_id="alt")  # ohne Feld

    state = _make_state(persona="warrior")
    state.world_briefing.contract_targets = [krieger, bauer]
    assert resolve_action_params(state, "propose_contract", "warrior")["to_player_id"] == "b"
    vorlage = resolve_action_params(state, "propose_from_template", "warrior")
    assert vorlage["params"]["slots"]["partner_id"] == "b"

    state.world_briefing.contract_targets = [krieger]
    assert resolve_action_params(state, "propose_contract", "warrior") == {}

    state.world_briefing.contract_targets = [alt]
    assert resolve_action_params(state, "propose_contract", "warrior")["to_player_id"] == "alt"
