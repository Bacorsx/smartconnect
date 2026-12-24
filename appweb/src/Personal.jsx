import { useState } from 'react'
import { api } from './api'
import Puertas from './Puertas'
import { hora, useAccion, useDatos } from './util'

export default function Personal({ alSalir }) {
  const [vista, setVista] = useState('hoy')
  const { datos, error, actualizar } = useDatos(() => api('app/inicio/'), 10)

  if (error?.estado === 401) {
    return <main><h1>Tu sesión terminó</h1><button onClick={alSalir}>Volver a entrar</button></main>
  }
  if (!datos) return <main>{error ? <><p className="error">{error.message}</p><button onClick={actualizar}>Reintentar</button></> : <p>Cargando</p>}</main>

  const vistas = [['hoy', 'Hoy'], ['puertas', 'Puertas'], ...(datos.gestion ? [['clinica', 'Clínica']] : [])]
  return (
    <>
      <header>
        <strong>{datos.nombre}</strong>
        <button className="enlace" onClick={alSalir}>Cerrar sesión</button>
      </header>
      <main>
        {error && <p className="aviso">{error.message} Los datos pueden estar desactualizados.</p>}
        {vista === 'hoy' && <Hoy datos={datos} actualizar={actualizar} />}
        {vista === 'puertas' && <MisPuertas />}
        {vista === 'clinica' && <Clinica clinica={datos.clinica} />}
      </main>
      <nav aria-label="Secciones">
        {vistas.map(([id, texto]) => (
          <button key={id} aria-current={vista === id ? 'page' : undefined} onClick={() => setVista(id)}>
            {texto}{id === 'clinica' && datos.clinica.alertas.length > 0 && <span className="cuenta" aria-label={`${datos.clinica.alertas.length} alertas`}>{datos.clinica.alertas.length}</span>}
          </button>
        ))}
      </nav>
    </>
  )
}

function Turno({ turno }) {
  if (!turno) return <p>No tienes turnos programados.</p>
  if (turno.ahora) return <p>En turno hasta las <strong>{hora(turno.fin)}</strong></p>
  return <p>Tu próximo turno: <strong>{new Date(turno.inicio).toLocaleDateString('es-CL', { weekday: 'long', day: 'numeric', month: 'long', timeZone: 'America/Santiago' })}, {hora(turno.inicio)}</strong></p>
}

function Hoy({ datos, actualizar }) {
  const activas = datos.citas.filter((c) => !['ATENDIDA', 'CANCELADA', 'NO_ASISTIO'].includes(c.estado))
  return (
    <>
      <h1>Hoy</h1>
      <Turno turno={datos.turno} />
      {datos.salas.length > 0 && <h2>Mis salas</h2>}
      <ul className="lista">{datos.salas.map((s) => <Sala key={s.id} sala={s} actualizar={actualizar} />)}</ul>
      <h2>{datos.gestion ? 'Citas de hoy' : 'Mis citas'} ({activas.length} por atender)</h2>
      {datos.citas.length === 0 && <p>No hay citas para hoy.</p>}
      <ul className="lista">{[...activas, ...datos.citas.filter((c) => !activas.includes(c))].map((c) =>
        <Cita key={c.id} cita={c} gestion={datos.gestion} actualizar={actualizar} />)}</ul>
    </>
  )
}

function Sala({ sala, actualizar }) {
  const [saliendo, setSaliendo] = useState(false)
  const { ocupado, error, hacer } = useAccion()
  const enviar = (ruta, cuerpo) => hacer(async () => {
    await api(`zonas/${sala.id}/${ruta}/`, cuerpo)
    setSaliendo(false)
    await actualizar()
  })
  return (
    <li>
      <div className="fila">
        <div><strong>{sala.nombre}</strong><span className={sala.estado === 'alerta' ? 'error' : 'apoyo'}>{sala.a_mi_cargo ? 'A tu cargo' : sala.texto}</span></div>
        {sala.puede_tomar && <button disabled={ocupado} onClick={() => enviar('tomar_encargo', {})}>Quedar a cargo</button>}
        {sala.puede_retirar && !saliendo && <button className="secundario" onClick={() => setSaliendo(true)}>Marcar retiro</button>}
      </div>
      {saliendo && (
        <div className="aviso">
          <p>Antes de retirar{sala.a_mi_cargo ? 'te' : ' a quien está a cargo'}, elige qué pasa con la sala:</p>
          <div className="botones">
            <button disabled={ocupado} onClick={() => enviar('retirar_encargo', { sala_vacia: true })}>Quedó vacía</button>
            {sala.relevos.map((r) => <button key={r.id} disabled={ocupado} onClick={() => enviar('retirar_encargo', { traspasar_a: r.id })}>Traspasar a {r.nombre}</button>)}
            <button className="secundario" onClick={() => setSaliendo(false)}>Seguir a cargo</button>
          </div>
        </div>
      )}
      {error && <p className="error" role="alert">{error}</p>}
    </li>
  )
}

const DELICADAS = ['CANCELADA', 'NO_ASISTIO']

function Cita({ cita, gestion, actualizar }) {
  const { ocupado, error, hacer } = useAccion()
  // Lo delicado se hace en la web, donde se ve la cita completa. Aquí, solo el avance normal.
  const pasos = cita.acciones.filter((a) => !DELICADAS.includes(a.estado))
  // Con el paciente citado hoy, marcar la llegada importa más que confirmar.
  const paso = pasos.find((a) => a.estado === 'EN_ESPERA') ?? pasos[0]
  return (
    <li>
      <div className="fila">
        <div>
          <strong>{hora(cita.inicio)} {cita.paciente_nombre}</strong>
          <span className="apoyo">{cita.box_nombre}{gestion && `, ${cita.profesional_nombre}`}</span>
          <span className={`etiqueta ${cita.estado.toLowerCase()}`}>{cita.estado_texto}</span>
        </div>
        {paso && <button className={paso.estado === 'EN_ESPERA' ? 'secundario' : ''} disabled={ocupado}
          onClick={() => hacer(async () => { await api(`citas/${cita.id}/estado/`, { estado: paso.estado }); await actualizar() })}
          aria-label={`${paso.texto}: ${cita.paciente_nombre}`}>{paso.texto}</button>}
      </div>
      {error && <p className="error" role="alert">{error}</p>}
    </li>
  )
}

function MisPuertas() {
  const { datos, error, actualizar } = useDatos(() => api('app/puertas/'), 10)
  return (
    <>
      <h1>Puertas</h1>
      {error && <p className="aviso">{error.message}</p>}
      {datos?.length === 0 && <p>No hay puertas con apertura desde la app para ti.</p>}
      {datos && <Puertas
        puertas={error ? datos.map((p) => ({ ...p, puede: false, detalle: 'Sin conexión' })) : datos}
        abrir={(id) => api(`equipos/${id}/abrir/`, {})}
        consultar={(id) => api(`ordenes/${id}/`)}
        alTerminar={actualizar}
      />}
    </>
  )
}

function Clinica({ clinica }) {
  return (
    <>
      <h1>Clínica</h1>
      {clinica.alertas.length > 0 && <>
        <h2>Alertas de puertas</h2>
        <ul className="lista">{clinica.alertas.map((a) => <li key={a.id}><strong>{a.equipo}</strong><span className="error">{a.texto}</span><span className="apoyo">{hora(a.inicio)}</span></li>)}</ul>
        <p><a href="/accesos/equipos/">Revisarlas en la web</a></p>
      </>}
      <h2>Salas</h2>
      <ul className="lista">{clinica.salas.map((s) => (
        <li key={s.id}><div className="fila"><strong>{s.nombre}</strong>
          <span className={`derecha ${s.estado === 'alerta' ? 'error' : s.estado === 'abierta' ? 'abierta' : 'apoyo'}`}>{s.libres !== null ? `${s.libres} de ${s.cupos} libres` : s.texto}</span></div></li>
      ))}</ul>
    </>
  )
}
