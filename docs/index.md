# Herosaver

Methodology to Save Configuration and STLs from websites using the THREE.JS framework for academic and educational purposes.

Please **Always** think about the **developers** of such websites and try to **support them whenever possible**, as without them, there would be no such tools.

This is based on some ideas from [TeaWithLucas](https://github.com/TeaWithLucas), with a focus on making UI lighter & code simpler. It had some issues exporting the current format, so I modernized it a bit, and made it work with current site.

## Usage

### Bookmarklet

You can drag these to your bookmark-bar:

- [Hero STL](javascript:(() => fetch('https://raw.githubusercontent.com/notnullgames/Herosaver/master/dist/herosaver.js').then(r => r.text()).then(eval).then(() => saveStl()))())
- [Hero OBJ](javascript:(() => fetch('https://raw.githubusercontent.com/notnullgames/Herosaver/master/dist/herosaver.js').then(r => r.text()).then(eval).then(() => saveObj()))())
- [Hero GLB (rigged)](javascript:(() => fetch('https://raw.githubusercontent.com/Manufanki/Herosaver/master/dist/herosaver.js').then(r => r.text()).then(eval).then(() => saveGlb()))())


Go to the page and click the bookmarklet, and it will save the file for you.


### Browser Console

You can also use the developer-console, if you like.

  1. Go to the intended website
  2. Open the Javascript Console [F12], then click on Console
  3. Paste the following

```js
// code-loader
g = u => fetch(u || 'https://raw.githubusercontent.com/notnullgames/Herosaver/master/dist/herosaver.js').then(r => r.text()).then(eval)

// get STL file
g().then(() => saveStl())

// get OBJ file
g().then(() => saveObj())

// get GLB file with armature (skeleton) + skin weights, e.g. for Blender
g().then(() => saveGlb())

// or
// subdivide 2 (increase smoothing quality)
g().then(() => saveStl(2))
```

### Rigged export (armature + weights)

`saveGlb()` (binary `.glb`) and `saveGltf()` (`.gltf` JSON) export the character as skinned meshes with one shared armature and all skin weights (more than 4 influences per vertex are kept as `JOINTS_1`/`WEIGHTS_1` etc.). STL and OBJ cannot hold a rig, so use these for animation/posing.

Options:

```js
// pose: 'bind' (default) - the armature rest pose is the model's bind pose (clean rig for re-posing).
//                          The pose you see on screen is stored as a one-frame action called "Pose".
//       'current'        - mesh and armature rest pose are exactly what you see on screen.
// scale: uniform scale of the whole export (default 1)
// frame: 'character' (default) - placement relative to the figure (no turntable rotation), parts line up with the
//        "<name>_TPose" armatures; 'world' - raw world placement
// armatures: also add every skeleton as extra armatures "<name>_TPose" and "<name>_Pose" (default true)
g().then(() => saveGlb({ pose: 'bind', scale: 1 }))
g().then(() => saveGlb({ armatures: false }))
// rig: the merged helper armature "Armature" is only added when the weights are readable (not on Heroforge);
// saveGlb({ rig: true }) forces it. Every mesh carries extras herosaver_group (human, items, baseplate,
// canine, hawk, ...), herosaver_skeleton and, for rigid parts, herosaver_bone
g().then(() => saveGlb({ pose: 'current' }))
```

In Blender use *File > Import > glTF 2.0 (.glb/.gltf)*. With `pose: 'bind'`, select the armature and assign the "Pose" action (Dope Sheet > Action Editor) to see the on-screen pose. Smoothing/subdivision is not applied to the rigged export; add a *Subdivision Surface* modifier in Blender instead.

### Armature only (T-pose)

`saveArmature()` downloads only the skeleton(s) of the figure as `.glb`, one armature per skeleton (e.g. hero, companion animals), each **twice**: `<name>_TPose` (bind pose, T/A-pose) and `<name>_Pose` (the pose you see on screen). Both use the same bone names. No mesh or weights are included; each armature has a tiny placeholder mesh so Blender imports it as a real armature (you can delete it).

```js
g().then(() => saveArmature())
// only one variant
g().then(() => saveArmature({ pose: 'bind' }))     // T-pose only
g().then(() => saveArmature({ pose: 'current' }))  // on-screen pose only
// bones: 'deform' (default: bones that move geometry + the joints connecting them, marked deform=false), 'useful' or 'all'
g().then(() => saveArmature({ bones: 'all' }))
// exclude: RegExp of bone names to leave out (default /faceCage/i: the ~950 facial-control bones; hair and
// eyebrows then follow the head). exclude: null keeps them. Works for saveGlb() too.
g().then(() => saveArmature({ exclude: null }))
```

### Rig your own STL in Blender

If you have your own (e.g. purchased) posed STL of the figure, `tools/blender_rig_stl.py` binds it to the exported armature:

1. Import your STL and the GLB from `saveArmature()` into Blender.
2. Move/rotate/scale the **STL** so it sits on the `<name>_Pose` armature (leave the armatures untouched).
3. Select the STL, open the script in the Scripting tab, set `pose_armature` / `tpose_armature` in `CONFIG`, run it.

It binds the mesh with automatic weights (deform bones only), poses the rig into the T-pose from `<name>_TPose` and, optionally, applies that as the new rest pose.

The on-screen pose armatures are exported relative to the character (`frame: 'character'`, default), so the site's turntable rotation is not baked in; use `saveArmature({ frame: 'world' })` for the raw world placement.

### development

You can run `npm start` to run a local watching dev-server, so you test the code on real site, and reload changes. Use this code to test in developer console:

```js
// code-loader, like in console directions, set this up once
g = u => fetch(u || 'http://localhost:1234/herosaver.js').then(r => r.text()).then(eval)

// get JSON of scene
g().then(() => saveJson())

// get STL
g().then(() => saveStl())
```


## Blender addon

`tools/herosaver_blender_addon.py`: install it via Edit > Preferences > Add-ons > Install from Disk.
File > Import > Herosaver (.glb) imports a `saveGlb()` file and sorts it into one collection per part
(human, items, baseplate and one per creature, e.g. canine, hawk), removes the merged helper armature and the
placeholders, and parents rigid parts (eyes, teeth, belt items) to their bone of the `_TPose` armature.
The sidebar (N) tab "Herosaver" runs it step by step: 1. Import, 2. Clean Meshes (merge by distance, triangles to quads), 3. Sort into Collections (also points the `_TPose`
bones along their chain, e.g. legs downwards, as Blender's glTF import leaves them sideways),
4. Sort Bones (sorts every bone into a bone collection: Core, Ears, Teeth, Eyes, Attach, Toes, Skirt, Twist, Fat,
Muscle, Curves, Thickness, Shape, Face, Helmet, Other; the panel's checkboxes show/hide each collection on all
`_TPose`/`_Pose` armatures, unchecked bones don't deform; nothing is deleted),
5. Bind with Automatic Weights (each `_TPose` armature gets the meshes of its collection, items go to the human,
the base stays static, items move rigidly with their bone, a held weapon with the hand's attach bone, wings with their wing bone,
left-side bones lose any weight on the right half and vice versa; ear bones only deform the ear meshes of their side, teeth bones only the teeth of their row, wing bones only the wing meshes of their side, so e.g. the hawk's body gets no weight from its wing bones; tail bones only deform tail meshes and saddle bones only the saddle, which in turn only follow those bones),
6. On-screen Pose (poses the `_TPose` armatures like the `_Pose` armatures in pose mode only and keys it into an action `<armature>_OnScreenPose`; the rest pose stays the T-pose, "Rest / Pose" switches between them).
7. Merge into One Mesh (copies the visible meshes in their current pose into a collection `Herosaver_Merged` and unites them with a Boolean union, Manifold solver, into one closed mesh; open parts are closed first and the helper copies are deleted; options: selected only, close open meshes, sheet thickness, solver).
One Click Solution (top of the panel) imports a GLB and runs all of these steps on it, keeping only the merged mesh; the Subdivision field next to it is the Subdivision Surface level applied to every mesh before the merge.
The meshes are sorted by collection, so move a mesh to another collection to bind it to another armature.
