"""Diagnósticos del contrato con código estable y detalle localizable."""


class ErrorContrato(ValueError):
    def __init__(self, codigo: str, detalle: str):
        super().__init__(detalle)
        self.codigo = codigo
        self.detalle = detalle
