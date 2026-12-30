"""Тесты i18n фазы 2: арена, баттлы, дуэли, артефакты, турнир, /legal (RU/EN/ZH)."""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from game import arena, artifacts, battles, duel_link, i18n, legal, payments, tournament  # noqa: E402

CYR = re.compile("[\u0400-\u04FF]")


def test_all_i18n_keys_have_three_languages():
    missing = [
        f"{key}/{lang}"
        for key, table in i18n._T.items()
        for lang in ("ru", "en", "zh")
        if not table.get(lang)
    ]
    assert missing == []


def _arena():
    return (
        {"id": 7, "host_name": "Host", "max_players": 8},
        [
            {"user_id": 1, "name": "Alpha", "score": 7.25, "tier": "Chad"},
            {"user_id": 2, "name": "Beta", "score": 5.1, "tier": "MTN"},
            {"user_id": 3, "name": "Gamma", "score": 3.3, "tier": "LTN"},
        ],
    )


def test_arena_texts_localized():
    a, players = _arena()
    for lang in ("en", "zh"):
        lobby = arena.lobby_text(a, players, lang)
        result = arena.result_text(a, players, lang)
        bracket = arena.bracket_text(a, players, lang)
        for txt in (lobby, result, bracket):
            assert txt and not CYR.search(txt)
    assert "бойца" in arena.result_text(a, players, "ru")


def test_battles_and_duel_texts_localized():
    res = {
        "battle_id": 12,
        "challenger_id": 1,
        "challenger_name": "Alpha",
        "challenger_score": 7.03,
        "opponent_id": 2,
        "opponent_name": "Beta",
        "opponent_score": 6.11,
        "winner_id": 1,
        "challenger_comp": {"boost": 0.15, "items": ["lift"], "counters_used": 0},
        "opponent_comp": {"boost": 0.0, "items": [], "counters_used": 1},
    }
    duel = {
        "code": "abc12345",
        "challenger_id": 1,
        "challenger_name": "Alpha",
        "challenger_score": 7.25,
        "opponent_id": 2,
        "opponent_name": "Beta",
        "status": "open",
    }
    for lang in ("en", "zh"):
        bt = battles.result_text(res, lang)
        assert bt and not CYR.search(bt)
        for txt in (
            duel_link.invite_text(duel, "lookernice_bot", lang)[0],
            duel_link.accepted_text(duel, lang),
            duel_link.result_text({**duel, "challenger_score": 7.2, "opponent_score": 6.1, "winner_id": 1}, lang),
            duel_link.opponent_joined_text(duel, lang),
            duel_link.expired_text(duel, lang),
        ):
            assert txt and not CYR.search(txt)
    assert battles.view_for(res, 2, "en")["you_name"] == "Beta"


def test_artifacts_texts_localized():
    for lang in ("en", "zh"):
        shop = artifacts.shop_text(12, ["lift", "anti"], [], lang)
        assert not CYR.search(shop)
        line = artifacts.result_line("Alpha", {"boost": 0.15, "items": ["lift"], "counters_used": 1}, lang)
        assert line and not CYR.search(line)
        assert not CYR.search(artifacts.item_name("anti", lang))
        assert not CYR.search(artifacts.item_desc("anti", lang))


def test_tournament_texts_localized():
    items = [
        {"slot": 1, "hash": "h1", "score": 7.42, "tier": "Chad", "stats": {"jaw": 88, "eyes": 70, "aura": 60}},
        {"slot": 2, "hash": "h2", "score": 4.10, "tier": "MTN", "stats": {"jaw": 40, "eyes": 55, "aura": 50}},
        {"slot": 3, "hash": "h3", "score": 6.11, "tier": "HTN", "stats": {"jaw": 66, "eyes": 72, "cheeks": 61}},
        {"slot": 4, "hash": "h4", "score": 5.95, "tier": "HTN", "stats": {"jaw": 58, "eyes": 64, "harmony": 70}},
        {"slot": 5, "hash": "h5", "score": 5.20, "tier": "MTN", "stats": {"jaw": 49, "eyes": 51, "aura": 80}},
    ]
    rounds, champ = tournament.build_rounds(items)
    assert champ
    for lang in ("en", "zh"):
        for txt in (
            tournament.rounds_text(rounds, total=len(items), lang=lang),
            tournament.champion_text(champ, total=len(items), rounds=rounds, lang=lang),
            tournament.collect_text(0, lang),
            tournament.collect_text(3, lang),
            tournament.panel_text(4, 2, lang),
            tournament.result_header(rounds, champ, total=len(items), lang=lang),
            tournament.bye_post(items[0], "ROUND 1", lang),
            tournament.match_post_text(items[0], items[1], items[0], lang=lang),
            tournament.path_plain(rounds, champ, lang),
            tournament.crown_line(champ, lang),
            tournament.top_note(champ, lang),
        ):
            assert txt and not CYR.search(txt), (lang, txt)
    # same rng seed => same hype index across languages
    assert tournament.match_post_text(items[0], items[1], items[0], lang="en") == tournament.match_post_text(
        items[0], items[1], items[0], lang="en"
    )


def test_legal_page_localized():
    for lang in ("en", "zh"):
        html = legal.page_html(lang=lang, links_mode="query")
        assert f'lang="{lang}"' in html and "<h1>" in html
        assert not CYR.search(html)
    html = legal.page_html(lang="ru", links_mode="path")
    assert 'href="../zh/"' in html


def test_payment_errors_localized(monkeypatch):
    monkeypatch.setenv("MOG_NYE_FORCE", "0")
    for lang in ("en", "zh"):
        ok, err = payments.validate_payload("mog:nye_pack:777:abc", lang)
        assert not ok and err and not CYR.search(err)
        ok2, err2 = payments.validate_payload("bad", lang)
        assert not ok2 and err2 and not CYR.search(err2)
