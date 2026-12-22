

def provision_bibit_products(sender, instance, created, **kwargs):
    """Saat varietas ditambah, siapkan katalog F0/F1/F2 dan material Botol."""
    if not created:
        return
    from .services import ensure_bibit_products

    ensure_bibit_products(instance)
