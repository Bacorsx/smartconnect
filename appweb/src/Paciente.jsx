import { useState } from 'react'
import { publica } from './api'
import Puertas from './Puertas'
import { dia, hora, useAccion, useDatos } from './util'

const TERMINADAS = ['CANCELADA', 'NO_ASISTIO', 'ATENDIDA']
const LLAVE = 'smartconnect-cita'

// La cita se guarda en el teléfono para mostrar el código aunque no haya internet.
export const citaGuardada = () => {
  try { return JSON.parse(localStorage.getItem(LLAVE)) } catch { return null }
}
export const guardarCita = (cita) => localStorage.setItem(LLAVE, JSON.stringify(cita))
export const olvidarCita = () => localStorage.removeItem(LLAVE)

export default function Paciente({ inicial, alSalir }) {
  const [codigo] = useState(inicial.codigo)
  const { datos, error, actualizar } = useDatos(async () => {
    const cita = await publica('mi-cita/', { codigo })
    guardarCita(cita)
    return cita
  }, 10)
  const cambio = useAccion()
  const [confirmando, setConfirmando] = useState(false)
  const cita = datos ?? inicial
  const terminada = TERMINADAS.includes(cita.estado)

  const pasar = (estado) => cambio.hacer(async () => {
    await publica('mi-cita/', { codigo, estado })
    setConfirmando(false)
    await actualizar()
  })

  if (error?.estado === 404) {
    return (
      <main>
        <h1>Esta cita ya no está disponible</h1>
        <p>El código venció. Si necesitas otra hora, llama a recepción.</p>
        <button onClick={alSalir}>Ingresar otro código</button>
      </main>
    )
  }

  return (
    <>
      <header>
        <strong>Hola, {cita.nombre}</strong>
        <button className="enlace" onClick={alSalir}>Cerrar</button>
      </header>
      <main>
        {error && <p className="aviso">{error.message} Los datos pueden estar desactualizados.</p>}
        <section className={`cita-grande ${terminada ? 'terminada' : ''}`}>
          <span>{dia(cita.inicio)}</span>
          <strong className="hora">{hora(cita.inicio)}</strong>
          <span>Con {cita.profesional}, {cita.box}</span>
          <span className="estado">{cita.estado_texto}</span>
        </section>

        {!terminada && !confirmando && cita.pasos.length > 0 && (
          <div className="botones">
            {cita.pasos.includes('CONFIRMADA') &&
              <button disabled={cambio.ocupado || !datos} onClick={() => pasar('CONFIRMADA')}>Confirmar asistencia</button>}
            {cita.pasos.includes('CANCELADA') &&
              <button className="secundario" disabled={!datos} onClick={() => setConfirmando(true)}>Cancelar cita</button>}
          </div>
        )}
        {confirmando && (
          <div className="aviso" role="alertdialog" aria-label="Cancelar la cita">
            <p><strong>¿Cancelar tu cita?</strong> La hora quedará libre para otra persona.</p>
            <div className="botones">
              <button className="peligro" disabled={cambio.ocupado} onClick={() => pasar('CANCELADA')}>Sí, cancelar</button>
              <button className="secundario" onClick={() => setConfirmando(false)}>Mantener cita</button>
            </div>
          </div>
        )}
        {cambio.error && <p className="error" role="alert">{cambio.error}</p>}

        {!terminada && (
          <>
            <h2>Al llegar</h2>
            {cita.estado === 'EN_ESPERA' ? <p>Ya registramos tu llegada. Te llamarán desde {cita.box}.</p>
              : cita.estado === 'EN_ATENCION' ? <p>Te están atendiendo en {cita.box}.</p>
              : cita.puertas.some((p) => p.puede)
                ? <p>Abre desde aquí o muestra tu código. En recepción también queda registrada tu llegada.</p>
                : <p>Podrás abrir desde las {hora(cita.abre_desde)}, 45 minutos antes de tu cita.</p>}
            {cita.estacionado ? <p><strong>Tu vehículo está en el estacionamiento.</strong></p> : cita.estacionamiento !== null && (
              <p>{cita.estacionamiento > 0
                ? <><strong>{cita.estacionamiento} {cita.estacionamiento === 1 ? 'cupo libre' : 'cupos libres'}</strong> en el estacionamiento ahora.</>
                : <strong>El estacionamiento está lleno ahora.</strong>}</p>
            )}
            <Puertas
              puertas={datos ? cita.puertas : cita.puertas.map((p) => ({ ...p, puede: false, detalle: 'Sin conexión' }))}
              abrir={(equipo) => publica('mi-cita/abrir/', { codigo, equipo })}
              consultar={(orden) => publica('mi-cita/orden/', { codigo, orden })}
              alTerminar={actualizar}
            />
            <p className="codigo-caja"><span>Tu código</span><strong className="codigo">{cita.codigo}</strong></p>
          </>
        )}
      </main>
    </>
  )
}
