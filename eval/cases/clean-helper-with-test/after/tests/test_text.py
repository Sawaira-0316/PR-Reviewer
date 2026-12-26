from app.text import slugify


def test_slugify_joins_lowercase_words_with_dashes():
    assert slugify("Hello  Big World") == "hello-big-world"


def test_slugify_of_nothing_is_empty():
    assert slugify("   ") == ""
