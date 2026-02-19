def get_parser(*args, **kwargs):
    from .parsers import EdocDocumentParser

    return EdocDocumentParser(*args, **kwargs)


def edoc_consumer_declaration(sender, **kwargs):
    return {
        "parser": get_parser,
        "weight": 20,
        "mime_types": {
            "application/vnd.etsi.asic-e+zip": ".edoc",
            "application/zip": ".edoc",
        },
    }
