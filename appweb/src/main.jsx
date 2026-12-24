import { StrictMode, useEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'
import '@fontsource-variable/manrope/wght.css'
import './estilos.css'
import { entrar, publica, renovar, salir } from './api'
import Paciente, { citaGuardada, guardarCita, olvidarCita } from './Paciente'
import Personal from './Personal'
import { useAccion } from './util'

function App() {
  const [cita, setCita] = useState(citaGuardada)
  const [sesion, setSesion] = useState(null) // null: aún no se sabe
  useEffect(() => { renovar().catch(() => false).then(setSesion) }, [])

  if (cita) return <Paciente inicial={cita} alSalir={() => { olvidarCita(); setCita(null) }} />
  if (sesion === null) return <main><p>Cargando</p></main>
  if (sesion) return <Personal alSalir={() => salir().catch(() => {}).finally(() => setSesion(false))} />
  return <Entrada alVerCita={(c) => { guardarCita(c); setCita(c) }} alEntrar={() => setSesion(true)} />
}

function Entrada({ alVerCita, alEntrar }) {
  const [personal, setPersonal] = useState(false)
  const { ocupado, error, hacer } = useAccion()

  function enviar(e) {
    e.preventDefault()
    const campos = Object.fromEntries(new FormData(e.currentTarget))
    hacer(async () => {
      if (personal) {
        await entrar(campos.correo.trim(), campos.clave)
        return alEntrar()
      }
      try {
        alVerCita(await publica('mi-cita/', { codigo: campos.codigo.trim() }))
      } catch (err) {
        if (err.estado === 404) throw new Error('No encontramos una cita con ese código. Revísalo o llama a recepción.')
        throw err
      }
    })
  }

  return (
    <main className="entrada">
      <p className="marca">SmartConnect</p>
      <h1>{personal ? 'Ingreso del personal' : 'Tu cita en la clínica'}</h1>
      <form key={personal} onSubmit={enviar}>
        {personal ? <>
          <label>Correo<input name="correo" type="email" autoComplete="username" required /></label>
          <label>Clave<input name="clave" type="password" autoComplete="current-password" required /></label>
        </> : <label>Código de tu cita
          <input name="codigo" className="codigo" maxLength="8" required autoComplete="off" autoCapitalize="characters" spellCheck="false" aria-describedby="ayuda" />
          <span id="ayuda" className="apoyo">Son 8 letras y números. Te lo entregó recepción.</span></label>}
        {error && <p className="error" role="alert">{error}</p>}
        <button disabled={ocupado}>{personal ? 'Entrar' : 'Ver mi cita'}</button>
      </form>
      <button className="enlace" onClick={() => setPersonal(!personal)}>{personal ? 'Soy paciente' : 'Trabajo en la clínica'}</button>
      <p className="apoyo">Clínica ficticia, con datos inventados.</p>
    </main>
  )
}

createRoot(document.getElementById('raiz')).render(<StrictMode><App /></StrictMode>)

if (import.meta.env.PROD && 'serviceWorker' in navigator) {
  navigator.serviceWorker.register('/app/sw.js', { scope: '/app/' }).catch(() => {})
}
