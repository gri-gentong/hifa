import pytest
from django.urls import reverse

pytestmark = pytest.mark.django_db


def _dashboard_html(client, user):
    client.force_login(user)
    response = client.get(reverse("dashboard"))
    assert response.status_code == 200
    return response.content.decode()


def test_boot_tema_memulihkan_atribut_dokumen_dari_cache(client, tenant, user):
    html = _dashboard_html(client, user)
    head = html.split("</head>", 1)[0]

    assert "hifa-theme:css:v5" in head
    for attr in ("hifaPalette", "hifaStyle", "hifaBg", "hifaSurface", "hifaMotion"):
        assert f"dataset.{attr}" in head, attr


def test_boot_akordeon_sidebar_dipulihkan_sebelum_konten_utama(client, tenant, user):
    html = _dashboard_html(client, user)

    assert 'id="hifa-nav-boot"' in html
    assert html.index('id="hifa-nav-boot"') < html.index("<main")
    script = html.split('id="hifa-nav-boot"', 1)[1].split("</script>", 1)[0]
    assert "hifa-nav-accordion:v1" in script
    assert ".nav-workflow-group[data-nav-group]" in script
