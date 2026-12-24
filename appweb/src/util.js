import { useCallback, useEffect, useRef, useState } from 'react'

const ZONA = 'America/Santiago'
const formato = (opciones) => new Intl.DateTimeFormat('es-CL', { timeZone: ZONA, ...opciones })
const HORA = formato({ hour: '2-digit', minute: '2-digit', hourCycle: 'h23' })
const DIA = formato({ weekday: 'long', day: 'numeric', month: 'long' })

export const hora = (iso) => HORA.format(new Date(iso))
export const dia = (iso) => {
  const texto = DIA.format(new Date(iso))
  return texto[0].toUpperCase() + texto.slice(1)
}

/** Pide datos al abrir y cada `segundos` mientras la app está a la vista. */
export function useDatos(cargar, segundos) {
  const [estado, setEstado] = useState({ datos: null, error: null })
  const funcion = useRef(cargar)
  funcion.current = cargar
  const vigente = useRef(0)

  const actualizar = useCallback(async () => {
    const turno = ++vigente.current
    try {
      const datos = await funcion.current()
      // Una respuesta atrasada no debe pisar a una más nueva.
      if (turno === vigente.current) setEstado({ datos, error: null })
    } catch (error) {
      if (turno === vigente.current) setEstado((e) => ({ ...e, error }))
    }
  }, [])

  useEffect(() => {
    actualizar()
    const alVolver = () => document.hidden || actualizar()
    const reloj = setInterval(alVolver, segundos * 1000)
    document.addEventListener('visibilitychange', alVolver)
    return () => {
      vigente.current = -1
      clearInterval(reloj)
      document.removeEventListener('visibilitychange', alVolver)
    }
  }, [actualizar, segundos])

  return { ...estado, actualizar }
}

/** Ejecuta una acción una sola vez aunque se toque dos veces, y guarda su error. */
export function useAccion() {
  const [ocupado, setOcupado] = useState(false)
  const [error, setError] = useState('')
  const enCurso = useRef(false)
  const hacer = async (accion) => {
    if (enCurso.current) return
    enCurso.current = true
    setOcupado(true)
    setError('')
    try {
      await accion()
    } catch (e) {
      setError(e.message)
    } finally {
      enCurso.current = false
      setOcupado(false)
    }
  }
  return { ocupado, error, hacer }
}
