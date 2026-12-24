import { useEffect, useRef, useState } from 'react'

const pausa = (ms) => new Promise((listo) => setTimeout(listo, ms))
const ESPERA_TIMBRE = 30_000

/**
 * Abrir tiene tres momentos: presionar el botón de la puerta, enviar la orden y saber si abrió.
 * `abrir(id)` y `consultar(ordenId)` cambian según sea personal o paciente.
 */
export default function Puertas({ puertas, abrir, consultar, alTerminar }) {
  const [activa, setActiva] = useState(null) // { id, fase, texto }
  const intento = useRef(0)
  useEffect(() => () => { intento.current++ }, [])

  async function iniciar(id) {
    const este = ++intento.current
    const vigente = () => este === intento.current
    const mostrar = (fase, texto) => vigente() && setActiva({ id, fase, texto })
    mostrar('espera', 'Conectando con la puerta')
    const limite = Date.now() + ESPERA_TIMBRE
    try {
      let respuesta = null
      while (!respuesta && vigente()) {
        try {
          respuesta = await abrir(id)
        } catch (e) {
          if (e.datos?.codigo !== 'falta_timbre') throw e
          if (Date.now() > limite) return mostrar('mal', 'Nadie presionó el botón de la puerta. Intenta de nuevo.')
          mostrar('timbre', 'Presiona ahora el botón que está junto a la puerta')
          await pausa(1000)
        }
      }
      if (!vigente()) return
      mostrar('espera', 'Abriendo')
      let orden = respuesta.orden
      while (vigente() && ['PENDIENTE', 'ENTREGADA'].includes(orden.estado)) {
        await pausa(700)
        orden = await consultar(orden.id)
      }
      if (orden.estado === 'EJECUTADA') mostrar('bien', 'Puerta abierta. Puedes pasar.')
      else mostrar('mal', `${orden.detalle}. Avisa a recepción.`)
    } catch (e) {
      // Un rechazo de las reglas trae el motivo en `detalle`.
      mostrar('mal', e.datos?.detalle ?? e.message)
    }
    if (vigente()) alTerminar?.()
  }

  function cancelar() {
    intento.current++
    setActiva(null)
  }

  return (
    <ul className="lista">
      {puertas.map((p) => {
        const esta = activa?.id === p.id ? activa : null
        const enCurso = esta && (esta.fase === 'espera' || esta.fase === 'timbre')
        return (
          <li key={p.id}>
            <div className="fila">
              <div>
                <strong>{p.nombre}</strong>
                <span className="apoyo">{p.zona}{!p.puede && `: ${p.detalle.toLowerCase()}`}</span>
              </div>
              {enCurso
                ? <button className="secundario" onClick={cancelar}>Cancelar</button>
                : <button disabled={!p.puede} onClick={() => iniciar(p.id)} aria-label={`Abrir ${p.nombre}`}>Abrir</button>}
            </div>
            <div role="status">{esta && <p className={`fase ${esta.fase}`}>{esta.texto}</p>}</div>
          </li>
        )
      })}
    </ul>
  )
}
