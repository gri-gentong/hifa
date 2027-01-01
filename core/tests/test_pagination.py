"""Tes helper paginasi bersama."""

import pytest
from django.core.paginator import Page
from django.test import RequestFactory

from core.pagination import paginate


@pytest.fixture
def rf():
    return RequestFactory()


@pytest.fixture
def items():
    return list(range(30))


def test_paginate_memakai_default_12_dan_balik_page(rf, items):
    page = paginate(items, rf.get("/"))
    assert isinstance(page, Page)
    assert page.paginator.per_page == 12
    assert page.number == 1
    assert page.paginator.count == 30


def test_paginate_menghormati_page_size(rf, items):
    page = paginate(items, rf.get("/?page=2"), page_size=25)
    assert page.paginator.per_page == 25
    assert page.number == 2
    assert len(page.object_list) == 5


def test_paginate_menghormati_parameter_kustom(rf, items):
    page = paginate(items, rf.get("/?movement_page=2"), page_size=10, parameter="movement_page")
    assert page.number == 2
    assert len(page.object_list) == 10


def test_paginate_kosong(rf):
    page = paginate([], rf.get("/"))
    assert page.paginator.count == 0
    assert list(page.object_list) == []