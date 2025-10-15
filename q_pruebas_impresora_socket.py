# pyinstaller POS-Impresion-Service-QS.spec

# # -*- mode: python ; coding: utf-8 -*-


# a = Analysis(
#     ['q_pruebas_impresora_socket.py'],
#     pathex=[],
#     binaries=[],
#     datas=[
#         ('config_impresoras.json', '.'),
#         ('C:\\Users\\localadmin\\Documents\\python\\venv\\Lib\\site-packages\\escpos', 'escpos'), 
#         ('C:\\Users\\localadmin\\Documents\\python\\venv\\Lib\\site-packages\\eventlet', 'eventlet'),
#         ('C:\\Users\\localadmin\\Documents\\python\\venv\\Lib\\site-packages\\engineio', 'engineio'),
#         ('C:\\Users\\localadmin\\Documents\\python\\venv\\Lib\\site-packages\\socketio', 'socketio'),
#     ],
#     hiddenimports = [
#         'eventlet',
#         'eventlet.hubs',
#         'eventlet.hubs.epoll',
#         'eventlet.hubs.kqueue',
#         'eventlet.hubs.poll',
#         'eventlet.hubs.select',
#         'eventlet.hubs.selects',
#         'eventlet.support',
#         'eventlet.greenio.base',
#         'escpos',
#         'flask_socketio',
#         'python_socketio',
#         'engineio',
#         'dns',
#         'dns.rdtypes',
#         'dns.rdtypes.ANY',
#         'dns.rdtypes.IN',
#         'dns.rdtypes.CH',
#         'dns.rdtypes.NONE',
#         'dns.rdtypes.dnskeybase',
#         'dns.version',
#         'dns.tsigkeyring',
#         'dns.asyncbackend',
#         'dns.btree',
#         'dns.wiredata',
#         'dns.btreezone',
#         'dns.dnssec',
#         'dns.e164',
#         'dns.namedict',
#         'win32print',
#         'win32api',
#         'usb.core',
#         'usb.util',
#     ],
#     hookspath=['.'],
#     hooksconfig={},
#     runtime_hooks=['runtime_fix.py'],
#     excludes=[],
#     noarchive=False,
#     optimize=0,
# )
# pyz = PYZ(a.pure)

# exe = EXE(
#     pyz,
#     a.scripts,
#     a.binaries,
#     a.datas,
#     [],
#     name='POS-Impresion-Service-QS',
#     debug=False,
#     bootloader_ignore_signals=False,
#     strip=False,
#     upx=True,
#     upx_exclude=[],
#     runtime_tmpdir=None,
#     console=False,
#     disable_windowed_traceback=False,
#     argv_emulation=False,
#     target_arch=None,
#     codesign_identity=None,
#     entitlements_file=None,
# )

import eventlet
eventlet.monkey_patch() 
import json
import os
import sys
import base64
from flask import Flask, request, jsonify
from flask_socketio import SocketIO, emit, join_room
from escpos.printer import File, Usb, Network
try:
    import win32print
    import win32api
    USB_MODE_NATIVE = True
except ImportError:
    import usb.core 
    import usb.util 
    USB_MODE_NATIVE = False
class WindowsPrinter(File):
    def __init__(self, printer_name):
        self.printer_name = printer_name
        self.handle = None
        self.doc_handle = None
        self.printer_status = "READY"
        super().__init__(self.printer_name)

    def open(self):
        try:
            self.handle = win32print.OpenPrinter(self.printer_name)
            doc_info = ("Raw ESC/POS Data", None, "RAW")
            self.doc_handle = win32print.StartDocPrinter(self.handle, 1, doc_info)
            win32print.StartPagePrinter(self.handle)
            self.doc_status = "OPEN"
        except Exception as e:
            self.printer_status = "ERROR"
            raise ConnectionError(f"No se pudo iniciar el trabajo de impresión en Windows: {e}")

    def _raw(self, msg):
        if self.doc_handle and self.doc_status == "OPEN":
            try:
                data = msg if isinstance(msg, bytes) else msg.encode('latin-1') 
                win32print.WritePrinter(self.handle, data)
            except Exception as e:
                self.printer_status = "ERROR"
                raise IOError(f"Error al escribir datos RAW en la impresora de Windows: {e}")
        else:
            raise IOError("El trabajo de impresión no está abierto.")

    def close(self):
        try:
            if self.doc_handle and self.doc_status == "OPEN":
                win32print.EndPagePrinter(self.handle)
                win32print.EndDocPrinter(self.handle)
                self.doc_status = "CLOSED"
        except Exception as e:
            app.logger.warning(f"Error al finalizar el trabajo de impresión: {e}")
        finally:
            if self.handle:
                win32print.ClosePrinter(self.handle)
                self.handle = None

app = Flask(__name__)
app.config['SECRET_KEY'] = 'mi_clave_secreta'
socketio = SocketIO(app, cors_allowed_origins="*", async_mode='eventlet') 


PLUGIN_IP = '127.0.0.1'
PLUGIN_PUERTO = 8000
CONFIG_FILE = 'config_impresoras.json'
TIPOS_VALIDOS = ['FILE', 'USB', 'NETWORK', 'WINDOWS'] 
ALINEACION_MAP = {
    0: 'left',
    1: 'center',
    2: 'right',
}

def cargar_configuracion():
    if not os.path.exists(CONFIG_FILE):
        return {}
    try:
        with open(CONFIG_FILE, 'r', encoding='utf-8') as f:
            contenido = f.read().strip() 
            if not contenido: 
                return {} 
            f.seek(0)
            return json.loads(contenido)
    except Exception as e:
        import sys
        print(f"ERROR al cargar JSON '{CONFIG_FILE}': {e}", file=sys.stderr)
        return {}

def guardar_configuracion(config):
    try:
        with open(CONFIG_FILE, 'w') as f:
            json.dump(config, f, indent=4) 
        return True
    except Exception as e:
        app.logger.error(f"Error al guardar la configuración: {e}")
        return False
    
def escanear_impresoras_locales():
    impresoras_encontradas = {}
    
    if USB_MODE_NATIVE:
        try:
            impresoras_windows = win32print.EnumPrinters(win32print.PRINTER_ENUM_LOCAL | win32print.PRINTER_ENUM_CONNECTIONS)
            for (flags, description, name, comment) in impresoras_windows:
                ruta = name 
                nombre_display = f"Windows - {name}"
                impresoras_encontradas[nombre_display] = {
                    "nombre": nombre_display,
                    "tipo": "WINDOWS",
                    "ruta": ruta,
                    "disponibles": True
                }
                app.logger.info(f"Impresora de Windows detectada: {name}")
                
        except Exception as e:
            app.logger.warning(f"Error al escanear impresoras de Windows (posiblemente no es Windows): {e}")
    if not impresoras_encontradas:
        app.logger.warning("Intentando escanear con pyusb...")
        try:
            dispositivos_usb = usb.core.find(find_all=True)
            if dispositivos_usb:
                for dev in dispositivos_usb:
                    dev_name = "Dispositivo USB Desconocido"
                    try:
                        dev_name_temp = usb.util.get_string(dev, dev.iProduct)
                        if dev_name_temp:
                            dev_name = dev_name_temp
                    except Exception:
                        pass
                    
                    vendor_id = hex(dev.idVendor)
                    product_id = hex(dev.idProduct)
                    ruta_id = f"{vendor_id},{product_id}"
                    nombre = f"USB - {dev_name} ({vendor_id}:{product_id})"
                    
                    rutas_existentes = [p['ruta'] for p in impresoras_encontradas.values()]
                    if ruta_id not in rutas_existentes:
                        impresoras_encontradas[nombre] = {
                            "nombre": nombre,
                            "tipo": "USB",
                            "ruta": ruta_id,
                            "disponibles": True
                        }
        except Exception as e:
            app.logger.warning(f"Error al escanear dispositivos USB con pyusb: {e}")
            
    return impresoras_encontradas


def inicializar_impresora(configuracion_impresora):
    nombre = configuracion_impresora.get('nombre')
    tipo = configuracion_impresora.get('tipo', 'FILE').upper()
    ruta = configuracion_impresora.get('ruta')
    
    if tipo not in TIPOS_VALIDOS:
        raise ValueError(f"Tipo de conexión '{tipo}' no soportado. Debe ser uno de: {', '.join(TIPOS_VALIDOS)}.")
    if not ruta:
        raise ValueError(f"No hay ruta configurada para la impresora '{nombre}'.")
    try:
        if tipo == 'FILE':
            printer = File(ruta)
        elif tipo == 'USB':
            if ',' not in ruta:
                 raise ValueError("Formato de ruta USB incorrecto. Esperado: VENDOR_ID,PRODUCT_ID")
            vendor_id, product_id = [int(i, 16) for i in ruta.split(',')]
            printer = Usb(vendor_id, product_id)
        elif tipo == 'NETWORK':
            if ':' in ruta:
                ip, port = ruta.split(':')
                port = int(port)
            else:
                ip, port = ruta, 9100 
            printer = Network(ip, port=port)
        elif tipo == 'WINDOWS':
            if not USB_MODE_NATIVE:
                raise NotImplementedError("La impresión WINDOWS solo es compatible con sistemas que soportan pywin32.")
            printer = WindowsPrinter(ruta) 
            printer.open() 
        return printer
    except ConnectionError as e:
        app.logger.error(f"Fallo de conexión en '{nombre}' ({tipo}:{ruta}): {e}")
        raise ConnectionError(f"No se pudo conectar a la impresora '{nombre}'. Verifique la configuración y la conexión. Error: {e}")
    except Exception as e:
        app.logger.error(f"Fallo general al inicializar '{nombre}' ({tipo}:{ruta}): {e}")
        raise ConnectionError(f"No se pudo conectar a la impresora '{nombre}'. Verifique la configuración. Error: {e}")


def procesar_operaciones(printer, operaciones):
    comando_map = {
        'Iniciar': lambda _: printer.hw('INIT'),
        'EstablecerEnfatizado': lambda args: printer.set(bold=args[0] if args else False),
        'EstablecerAlineacion': lambda args: printer.set(align=ALINEACION_MAP.get(args[0], 'left')),
        'EstablecerDobleAncho': lambda args: printer.set(double_width=args[0] if args else False), 
        'EscribirTexto': lambda args: printer.text(str(args[0])),
        'Feed': lambda args: [printer.control('LF') for _ in range(int(args[0]))],
        'Corte': lambda _: printer.cut(mode='FULL'),
        'CortarPapel': lambda _: printer.cut(mode='FULL'),
        'AbrirCaja': lambda args: printer.cashdraw(pin=int(args[0]) if args and len(args)>0 else 2),
        'ImprimirBarcode': lambda args: printer.barcode(
            args[0], args[1], 
            height=args[2] if len(args) > 2 else 64, 
            width=int(args[3]) if len(args) > 3 else 2,
            function_type='B', font='b'
        ),
        'ImprimirImagen': lambda args: printer.image(args[0]),
    }

    for i, op in enumerate(operaciones):
        nombre = op.get('nombre')
        args = op.get('argumentos', [])

        if nombre in comando_map:
            try:
                if args is None:
                    comando_map[nombre]()
                else:
                    comando_map[nombre](args)
            except Exception as e:
                app.logger.error(f"Error en la operación '{nombre}' (índice {i}): {e}")
                try:
                    printer.text(f"\n[ERROR] Operación '{nombre}' falló: {e}\n")
                except:
                    pass
        else:
            app.logger.warning(f"Comando desconocido: {nombre}. Ignorando.")



@app.before_request
def handle_options_requests():
    if request.method == 'OPTIONS':
        response_headers = {
            'Access-Control-Allow-Origin': '*', 
            'Access-Control-Allow-Methods': 'GET, POST, PUT, DELETE, OPTIONS',
            'Access-Control-Allow-Headers': 'Content-Type, Authorization',
            'Access-Control-Max-Age': '86400'
        }
        return ('', 204, response_headers)

@app.after_request
def add_cors_headers(response):
    if request.method != 'OPTIONS': 
        response.headers['Access-Control-Allow-Origin'] = '*'
        response.headers['Access-Control-Allow-Methods'] = 'GET, POST, OPTIONS, PUT, DELETE'
        response.headers['Access-Control-Allow-Headers'] = 'Content-Type, Authorization'
    return response

## WEB SOCKET LOGIC
@socketio.on('connect')
def handle_connect():
    app.logger.info('Cliente WebSocket (TPV) conectado.')

@socketio.on('joinEstablecimiento')
def handle_join_establecimiento(establecimiento_id):
    sala = f"establecimiento-{establecimiento_id}"
    join_room(sala)
    app.logger.info(f'TPV unido a la sala: {sala}')

@socketio.on('printJob')
def handle_print_job(data):
    nombre_impresora = data.get('nombreImpresora')
    operaciones = data.get('operaciones', [])
    tipo_impresion = data.get('tipoImpresion')
    pedido_id = data.get('pedidoId')

    app.logger.info(f"Recibida tarea '{tipo_impresion}' para Pedido {pedido_id} en {nombre_impresora}.")

    if not nombre_impresora or not operaciones:
        app.logger.error("Payload de 'printJob' incompleto.")
        return 

    impresoras = cargar_configuracion()
    config_impresora = impresoras.get(nombre_impresora)

    if not config_impresora:
        app.logger.error(f"Impresora '{nombre_impresora}' no configurada en el plugin.")
        return 

    printer = None 
    try:
        printer = inicializar_impresora(config_impresora)
        procesar_operaciones(printer, operaciones)
        app.logger.info(f"Impresión de {tipo_impresion} exitosa en '{nombre_impresora}'.")

    except ConnectionError as e:
        app.logger.error(f"Fallo de conexión en impresión (WS): {e}")
    except Exception as e:
        app.logger.error(f"Error general durante impresión (WS): {e}")
        
    finally:
        if printer and config_impresora.get('tipo') == 'WINDOWS':
            try:
                printer.close()
            except Exception:
                pass
        elif printer:
            pass
@app.route('/imprimir', methods=['POST'])
def imprimir():
    data = request.json
    nombre_impresora = data.get('nombreImpresora')
    operaciones = data.get('operaciones', [])

    if not nombre_impresora:
        return jsonify({"resultado": "Error", "mensaje": "Falta 'nombreImpresora' en el payload."}), 400

    impresoras = cargar_configuracion()
    config_impresora = impresoras.get(nombre_impresora)

    if not config_impresora:
        return jsonify({"resultado": "Error", "mensaje": f"Impresora '{nombre_impresora}' no configurada."}), 404
    
    printer = None 
    try:
        printer = inicializar_impresora(config_impresora)
        procesar_operaciones(printer, operaciones)
        return jsonify({"resultado": "OK", "mensaje": f"Comandos enviados a '{nombre_impresora}'."}), 200

    except ConnectionError as e:
        return jsonify({"resultado": "Error", "mensaje": str(e)}), 503 
        
    except Exception as e:
        app.logger.error(f"Error general durante la impresión: {e}")
        return jsonify({"resultado": "Error", "mensaje": f"Error interno del plugin: {e}"}), 500
        
    finally:
        if printer:
            try:
                printer.close()
            except Exception as e:
                app.logger.warning(f"Error al intentar cerrar la conexión de la impresora: {e}")

@app.route('/impresoras', methods=['GET'])
def obtener_impresoras():
    config_guardada = cargar_configuracion()
    impresoras_locales = escanear_impresoras_locales()
    impresoras_listado = list(config_guardada.values()) 
    nombres_guardados = config_guardada.keys()
    for nombre_escaneado, config_escaneada in impresoras_locales.items():
        if nombre_escaneado not in nombres_guardados:
            impresoras_listado.append(config_escaneada)
            
    return jsonify(impresoras_listado), 200

@app.route('/impresoras', methods=['POST'])
def configurar_impresora():
    data = request.json
    nombre = data.get('nombre')
    tipo = data.get('tipo', 'FILE').upper()
    ruta = data.get('ruta')
    if not nombre or not ruta:
        return jsonify({"resultado": "Error", "mensaje": "Faltan campos obligatorios (nombre, ruta)."}), 400
    if tipo not in TIPOS_VALIDOS:
        return jsonify({
            "resultado": "Error", 
            "mensaje": f"Tipo de conexión '{tipo}' no válido. Debe ser uno de: {', '.join(TIPOS_VALIDOS)}."
        }), 400
    impresoras = cargar_configuracion()
    impresoras[nombre] = {"nombre": nombre, "tipo": tipo, "ruta": ruta}
    if guardar_configuracion(impresoras):
        return jsonify({"resultado": "OK", "mensaje": f"Impresora '{nombre}' guardada."}), 200
    else:
        return jsonify({"resultado": "Error", "mensaje": "No se pudo guardar la configuración en el disco."}), 500
        
@app.route('/impresoras', methods=['DELETE'])
def eliminar_impresora():
    data = request.json
    nombre = data.get('nombre')
    if not nombre:
        nombre = request.args.get('nombre')
        if not nombre:
            return jsonify({"resultado": "Error", "mensaje": "Falta 'nombre' de la impresora a eliminar."}), 400
    impresoras = cargar_configuracion()
    if nombre not in impresoras:
        return jsonify({"resultado": "Error", "mensaje": f"Impresora '{nombre}' no encontrada en la configuración."}), 404
    del impresoras[nombre]
    if guardar_configuracion(impresoras):
        return jsonify({"resultado": "OK", "mensaje": f"Impresora '{nombre}' eliminada de la configuración."}), 200
    else:
        return jsonify({"resultado": "Error", "mensaje": "No se pudo guardar la nueva configuración en el disco."}), 500
if __name__ == '__main__':
    print(f"=====================================================")
    if USB_MODE_NATIVE:
        print(f"| PLUGIN DE IMPRESIÓN CON MODO NATIVO WINDOWS |")
    else:
        print(f"| PLUGIN DE IMPRESIÓN CON MODO USB/pyusb (FALLBACK) |")
    print(f"| INICIADO EN {PLUGIN_IP}:{PLUGIN_PUERTO} |")
    print(f"| USANDO WebSocket (SocketIO) |")
    print(f"=====================================================")
    print("Impresoras configuradas:", list(cargar_configuracion().keys()))
    socketio.run(app, host=PLUGIN_IP, port=PLUGIN_PUERTO, debug=False)