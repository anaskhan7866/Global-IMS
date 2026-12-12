import pytest

PAGES = ['/', '/inventory/', '/add-inventory/', '/employees/', '/vendor-orders/', '/daily-core-box/', '/dashboard/']


@pytest.mark.parametrize('url', PAGES)
def test_pages_render_when_signed_in(web, url):
    response = web.get(url)
    assert response.status_code == 200, response.text[:2000]
    assert 'Global-IMS' in response.text
