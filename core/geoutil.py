"""Small geodesy helpers (pure Python, no QGIS import)."""


def utm_epsg(lon, lat):
    """EPSG code of the WGS 84 UTM zone containing (lon, lat) in degrees."""
    if not (-180.0 <= lon <= 180.0 and -90.0 <= lat <= 90.0):
        raise ValueError(f"Coordinates out of range: lon={lon}, lat={lat}")
    zone = min(60, int((lon + 180.0) // 6) + 1)
    return (32600 if lat >= 0 else 32700) + zone
