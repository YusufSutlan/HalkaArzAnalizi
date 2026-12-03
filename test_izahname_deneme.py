"""İzahname hattı: deneme sınırı, kredi bitince durma, token günlüğü."""
import io
import json
import sys
import urllib.error
import urllib.request

import pytest

import Izahnameisle as iz

URL = "https://ornek.test/izahname.pdf"


@pytest.fixture
def ortam(tmp_path, monkeypatch):
    monkeypatch.setattr(iz, "DURUM", iz.LLMDurumu())
    monkeypatch.setattr(iz, "CIKTI_DIZINI", tmp_path)
    monkeypatch.setattr(iz, "LLM_ANAHTAR", "x")
    monkeypatch.setattr(iz, "LLM_SAGLAYICI", "gemini")
    monkeypatch.setattr(iz, "KESIF_AKTIF", False)
    monkeypatch.setattr(iz, "halkarz_listesi_al",
                        lambda: [{"ad": "A", "url": "u"}, {"ad": "B", "url": "u"}])
    monkeypatch.setattr(iz, "izahname_linki_al", lambda u: URL)
    monkeypatch.setattr(iz, "pdf_indir", lambda u, h: True)
    monkeypatch.setattr(iz, "aday_pencereler", lambda p: [[0]])
    monkeypatch.setattr(iz, "sayfalari_goruntuye_cevir",
                        lambda *a, **k: ([b"g"], True))
    return tmp_path


def calistir(monkeypatch, *arg):
    monkeypatch.setattr(sys, "argv", ["iz", *arg])
    return iz.main()


def ag(monkeypatch, yanit):
    sayac = []

    def urlopen(istek, timeout=0):
        sayac.append(1)
        y = yanit() if callable(yanit) else yanit
        if isinstance(y, Exception):
            raise y
        return io.BytesIO(json.dumps(y).encode())
    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    return sayac


def http(kod, mesaj="x"):
    return lambda: urllib.error.HTTPError(
        "u", kod, "m", {}, io.BytesIO(json.dumps({"error": {"message": mesaj}}).encode()))


BOS = {"candidates": [{"content": {"parts": [{"text": '{"kalemler": {}}'}]}}],
       "usageMetadata": {"promptTokenCount": 100, "candidatesTokenCount": 7,
                         "thoughtsTokenCount": 5}}


def test_iki_denemeden_sonra_atlanir_url_degisince_sifirlanir(ortam, monkeypatch):
    n = ag(monkeypatch, BOS)
    for beklenen in (2, 4, 4):
        assert calistir(monkeypatch) == 0
        assert len(n) == beklenen
    monkeypatch.setattr(iz, "izahname_linki_al", lambda u: URL + "?yeni")
    calistir(monkeypatch)
    assert len(n) == 6
    assert json.loads((ortam / "a.json").read_text())["deneme_sayisi"] == 1


def test_zorla_siniri_yok_sayar(ortam, monkeypatch):
    n = ag(monkeypatch, BOS)
    for _ in range(3):
        calistir(monkeypatch, "--zorla")
    assert len(n) == 6


@pytest.mark.parametrize("hata", [
    http(402), http(429, "Your prepayment credits are depleted")])
def test_kredi_bitince_durur_ve_kaydi_ezmez(ortam, monkeypatch, hata):
    eski = json.dumps({"izahname_url": URL, "guvenilir": False, "deneme_sayisi": 1})
    (ortam / "a.json").write_text(eski)
    n = ag(monkeypatch, hata)
    assert calistir(monkeypatch) == iz.CIKIS_KREDI_BITTI
    assert len(n) == 1
    assert (ortam / "a.json").read_text() == eski


@pytest.mark.parametrize("hata", [
    http(503), http(429), lambda: urllib.error.URLError("dns"), TimeoutError])
def test_gecici_hata_deneme_sayilmaz(ortam, monkeypatch, hata):
    n = ag(monkeypatch, hata)
    for _ in range(3):
        assert calistir(monkeypatch) == 0
    assert len(n) == 6
    assert not list(ortam.glob("*.json"))


def test_kredi_nakitte_biterse_guvenilir_sonuc_kaydedilir(ortam, monkeypatch):
    ag(monkeypatch, BOS)
    monkeypatch.setattr(iz, "llm_ciktisini_isle",
                        lambda ham, slug: iz.FinansalSonuc(slug=slug, guvenilir=True))

    def nakit(*a):
        iz.DURUM.kredi_bitti = True
        raise iz.KrediBitti("x")
    monkeypatch.setattr(iz, "nakit_tamamla", nakit)
    assert calistir(monkeypatch) == iz.CIKIS_KREDI_BITTI
    assert json.loads((ortam / "a.json").read_text())["guvenilir"] is True
    assert not (ortam / "b.json").exists()


@pytest.mark.parametrize("yanit,isaretli,kod", [
    (BOS, True, 0), (http(503), False, 0), (http(402), False, 3)])
def test_nakit_yalniz_gercek_yanitta_isaretlenir(ortam, monkeypatch, yanit, isaretli, kod):
    (ortam / "a.json").write_text(json.dumps(
        {"slug": "a", "izahname_url": URL, "guvenilir": True, "guncel": {"Hasilat": 1}}))
    monkeypatch.setattr(iz, "nakit_sayfalari_bul", lambda *a: [1])
    ag(monkeypatch, yanit)
    assert calistir(monkeypatch, "--nakit-tamamla") == kod
    assert bool(json.loads((ortam / "a.json").read_text()).get("nakit_denendi")) is isaretli


def test_token_sayilari_gunlukte(ortam, monkeypatch, caplog):
    ag(monkeypatch, BOS)
    with caplog.at_level("INFO"):
        calistir(monkeypatch)
    assert "girdi 100, çıktı 7, düşünme 5" in caplog.text
    assert "Token toplamı: 2 çağrı, girdi 200, çıktı 14, düşünme 10" in caplog.text
