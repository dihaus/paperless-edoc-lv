from django.apps import AppConfig


class PaperlessEdocConfig(AppConfig):
    name = "paperless_edoc"
    verbose_name = "Paperless EDOC"

    def ready(self):
        from documents.signals import document_consumer_declaration

        from .signals import edoc_consumer_declaration

        document_consumer_declaration.connect(edoc_consumer_declaration)
        AppConfig.ready(self)
