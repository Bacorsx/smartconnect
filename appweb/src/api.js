// Única puerta de salida hacia la API. El token de acceso vive solo en memoria.
let acceso = null

export class ErrorApi extends Error {
  constructor(mensaje, estado, datos) {
    super(mensaje)
    this.estado = estado // 0: no hubo respuesta
    this.datos = datos
  }
}

function mensajeDe(datos, estado) {
  // La API devuelve los errores de reglas dentro de `errors`, agrupados por campo.
  const primero = datos?.errors && Object.values(datos.errors).flat()[0]
  if (typeof primero === 'string') return primero
  if (typeof datos?.detail === 'string') return datos.detail
  return estado >= 500 ? 'El servidor tuvo un problema. Intenta de nuevo.' : 'No se pudo completar la acción.'
}

async function pedir(ruta, { cuerpo, metodo } = {}) {
  let r
  try {
    r = await fetch(`/api/${ruta}`, {
      method: metodo ?? (cuerpo === undefined ? 'GET' : 'POST'),
      headers: {
        ...(cuerpo !== undefined && { 'Content-Type': 'application/json' }),
        ...(acceso && { Authorization: `Bearer ${acceso}` }),
      },
      body: cuerpo === undefined ? undefined : JSON.stringify(cuerpo),
      signal: AbortSignal.timeout(10000),
    })
  } catch {
    throw new ErrorApi('Sin conexión. Revisa tu internet.', 0)
  }
  const datos = await r.json().catch(() => null)
  if (!r.ok) throw new ErrorApi(mensajeDe(datos, r.status), r.status, datos)
  return datos
}

// ---------- Sesión del personal ----------

export async function renovar() {
  acceso = null
  acceso = (await pedir('auth/app/refresh/', { cuerpo: {} })).access
  return Boolean(acceso)
}

export async function entrar(email, password) {
  acceso = null
  try {
    acceso = (await pedir('auth/app/login/', { cuerpo: { email, password } })).access
  } catch (e) {
    if (e.estado === 401) throw new ErrorApi('Correo o clave incorrectos. Tras 5 errores la cuenta se bloquea 15 minutos.', 401)
    throw e
  }
}

export async function salir() {
  await pedir('auth/app/logout/', { cuerpo: {} })
  acceso = null
}

/** Llamada con sesión. Si el token de una hora venció, lo renueva y repite una vez. */
export async function api(ruta, cuerpo) {
  try {
    return await pedir(ruta, { cuerpo })
  } catch (e) {
    if (e.estado !== 401 || !(await renovar())) throw e
    return pedir(ruta, { cuerpo })
  }
}

// ---------- Paciente: se identifica con el código de su cita ----------

export const publica = (ruta, cuerpo) => pedir(ruta, { cuerpo })
