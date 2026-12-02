// Guards against invalid numbers (NaN/Infinity) in an export. The site hides parts by scaling
// bones to zero; decomposing such matrices yields NaN rotations, which make glTF files unreadable.

const finite = v => Number.isFinite(v.x) && Number.isFinite(v.y) && Number.isFinite(v.z) && (v.w === undefined || Number.isFinite(v.w))

// Matrix4.decompose that never returns NaN (zero-scale axes -> identity rotation, scale 0)
export const safeDecompose = (m, p, q, s) => {
  m.decompose(p, q, s)
  if (!finite(p)) p.set(0, 0, 0)
  if (!finite(q) || q.lengthSq() < 1e-12) q.set(0, 0, 0, 1)
  else q.normalize()
  if (!finite(s)) s.set(1, 1, 1)
  return m
}

const finiteMatrix = m => m.elements.every(Number.isFinite)

// last line of defence before exporting: replace any non-finite value
export const sanitizeExport = (scene, animations = []) => {
  let fixed = 0
  scene.traverse(o => {
    if (!finite(o.position)) { o.position.set(0, 0, 0); fixed++ }
    if (!finite(o.quaternion)) { o.quaternion.set(0, 0, 0, 1); fixed++ }
    if (!finite(o.scale)) { o.scale.set(1, 1, 1); fixed++ }
    if (o.isSkinnedMesh && o.skeleton) {
      o.skeleton.boneInverses.forEach(m => { if (!finiteMatrix(m)) { m.identity(); fixed++ } })
    }
    if (o.geometry && o.geometry.attributes) {
      for (const name of Object.keys(o.geometry.attributes)) {
        const a = o.geometry.attributes[name].array
        for (let i = 0; i < a.length; i++) if (!Number.isFinite(a[i])) { a[i] = 0; fixed++ }
      }
    }
  })
  for (const clip of animations) {
    for (const track of clip.tracks) {
      const v = track.values
      const size = track.getValueSize()
      for (let i = 0; i < v.length; i += size) {
        let bad = false
        for (let k = 0; k < size; k++) if (!Number.isFinite(v[i + k])) bad = true
        if (!bad) continue
        fixed++
        const fill = /quaternion$/.test(track.name) ? [0, 0, 0, 1] : /scale$/.test(track.name) ? [1, 1, 1] : [0, 0, 0]
        for (let k = 0; k < size; k++) v[i + k] = fill[k]
      }
    }
  }
  if (fixed) console.warn('Herosaver: replaced', fixed, 'invalid values (zero-scaled/hidden bones)')
  return fixed
}
