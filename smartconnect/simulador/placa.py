"""Placa SIMULADA: hace por HTTP lo mismo que haría el ESP8266 de una puerta.

No usa Django ni la base de datos, igual que la placa real: solo conoce la dirección
de la API y su propia clave.

    python simulador/placa.py

Con la placa andando, escribe:
    tarjeta DE0003C3   acercar una tarjeta
    codigo ABCD2345    presentar el código de una cita
    boton              abrir desde adentro con el botón de salida
    timbre             presionar el botón exterior, para abrir con la app
    forzar             empujar la puerta sin autorización
    dejar              dejar abierta la puerta (otra vez para soltarla)
    trabar             el motor no se mueve (otra vez para repararlo)
    red                cortar la conexión (otra vez para recuperarla)
    esperar 5          no hacer nada por 5 segundos
    fin
"""
import argparse
import getpass
import json
import os
import queue
import sys
import threading
import time
import urllib.error
import urllib.request

SEGUNDOS_ABIERTA = 4


class Placa:
    def __init__(self, url, clave, decir=print, reloj=time.monotonic):
        self.url, self.clave, self.decir, self.reloj = url.rstrip('/'), clave, decir, reloj
        self.puerta = 'CERRADA'      # lo que ve el sensor de la puerta
        self.cierra_a_las = None
        self.boton = self.timbre = self.sostenida = self.trabada = self.sin_red = False
        self.ultima_orden = 0
        self.por_confirmar = []      # se reintenta hasta que la API responda

    # ---------- Comunicación ----------

    def enviar(self, ruta, datos):
        """Devuelve la respuesta, o None si no hay conexión."""
        if self.sin_red:
            return None
        pedido = urllib.request.Request(
            f'{self.url}/api/{ruta}', json.dumps(datos).encode(), method='POST',
            headers={'Authorization': f'Lector {self.clave}', 'Content-Type': 'application/json'})
        try:
            with urllib.request.urlopen(pedido, timeout=3) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 401:
                raise SystemExit('La API no reconoce la clave de este equipo.')
            try:
                return json.load(e)  # un 403 trae el motivo del rechazo
            except ValueError:
                return None
        except (OSError, ValueError):
            return None

    # ---------- Lo que hace la placa ----------

    def leer(self, **datos):
        inicio = self.reloj()
        r = self.enviar('acceso/', datos)
        if r is None:
            # Sin red no se abre desde afuera. Desde adentro, el botón sigue funcionando.
            self.decir('Luz roja: la API no respondió, la puerta sigue cerrada.')
            return
        permitido = r.get('resultado') == 'PERMITIDO'
        self.decir(f"Luz {'verde' if permitido else 'roja'}: {r.get('detalle', 'lectura no válida')}.")
        self.cumplir(r.get('orden'), inicio)

    def cumplir(self, orden, pedida_a_las):
        """Abre si la orden es nueva y no venció por el camino. Luego informa lo que marcó el sensor."""
        if not orden or orden['id'] <= self.ultima_orden:
            return
        if self.reloj() - pedida_a_las >= orden['segundos']:
            self.decir('La orden llegó vencida: no se abre.')
            return
        self.ultima_orden = orden['id']
        if not self.trabada:
            self.abrir()
        self.decir('Puerta abierta.' if not self.trabada else 'El motor no se movió.')
        self.por_confirmar.append((orden['id'], not self.trabada))

    def abrir(self):
        self.puerta, self.cierra_a_las = 'ABIERTA', self.reloj() + SEGUNDOS_ABIERTA

    def paso(self):
        """Una vuelta del ciclo principal. La placa la repite cada segundo."""
        if self.puerta == 'ABIERTA' and not self.sostenida and self.reloj() >= self.cierra_a_las:
            self.puerta = 'CERRADA'
            self.decir('Puerta cerrada.')
        while self.por_confirmar:
            orden, abrio = self.por_confirmar[0]
            if self.enviar(f'equipo/ordenes/{orden}/', {'abrio': abrio}) is None:
                break
            self.por_confirmar.pop(0)
        inicio = self.reloj()
        r = self.enviar('equipo/latido/', {'puerta': self.puerta, 'boton_salida': self.boton, 'timbre': self.timbre})
        if r is not None:
            self.boton = self.timbre = False
            if r.get('orden'):
                self.decir('Llegó una orden de apertura.')
            self.cumplir(r.get('orden'), inicio)

    # ---------- Lo que le pasa a la puerta ----------

    def accion(self, texto):
        nombre, _, valor = texto.strip().partition(' ')
        if nombre == 'tarjeta' and valor:
            self.leer(uid=valor.strip())
        elif nombre == 'codigo' and valor:
            self.leer(codigo=valor.strip())
        elif nombre == 'boton':
            self.boton = True
            self.abrir()
            self.decir('Abierta desde adentro.')
        elif nombre == 'timbre':
            self.timbre = True
            self.decir('Alguien presionó el botón exterior.')
        elif nombre == 'forzar':
            self.abrir()
            self.decir('Alguien forzó la puerta.')
        elif nombre == 'dejar':
            self.sostenida = not self.sostenida
            self.decir('La puerta quedará abierta.' if self.sostenida else 'La puerta puede cerrarse.')
        elif nombre == 'trabar':
            self.trabada = not self.trabada
            self.decir('Motor trabado.' if self.trabada else 'Motor reparado.')
        elif nombre == 'red':
            self.sin_red = not self.sin_red
            self.decir('Conexión cortada.' if self.sin_red else 'Conexión recuperada.')
        elif nombre:
            self.decir('No entiendo. Usa: tarjeta, codigo, boton, timbre, forzar, dejar, trabar, red, esperar o fin.')


def main():
    parser = argparse.ArgumentParser(description='Placa simulada de una puerta.')
    parser.add_argument('--url', default='http://127.0.0.1:8000')
    opciones = parser.parse_args()
    # La clave no va como argumento: quedaría en el historial de la consola.
    clave = os.environ.get('PLACA_CLAVE') or getpass.getpass('Credencial del equipo (no se verá al pegarla): ')
    placa = Placa(opciones.url, clave.strip(), decir=lambda t: print(time.strftime('%H:%M:%S'), t, flush=True))

    ordenes = queue.Queue()

    def leer_teclado():
        for linea in sys.stdin:
            ordenes.put(linea.strip())

    threading.Thread(target=leer_teclado, daemon=True).start()
    print('Placa simulada en marcha. Escribe "tarjeta <uid>", "timbre", "boton", "forzar", "trabar", "red" o "fin".', flush=True)
    esperar_hasta = 0
    while True:
        placa.paso()
        if time.monotonic() >= esperar_hasta and not ordenes.empty():
            texto = ordenes.get()
            if texto == 'fin':
                return
            if texto.startswith('esperar '):
                segundos = texto.split()[1]
                esperar_hasta = time.monotonic() + (int(segundos) if segundos.isdigit() else 0)
            else:
                placa.accion(texto)
                placa.paso()  # la confirmación sale de inmediato, sin esperar un segundo
        time.sleep(1)


if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        pass
