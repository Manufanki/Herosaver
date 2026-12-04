# Herosaver

Methodology to Save Configuration and STLs from websites using the THREE.JS framework for academic and educational purposes.

Please **Always** think about the **developers** of such websites and try to **support them whenever possible**, as without them, there would be no such tools.

This is based on some ideas from [TeaWithLucas](https://github.com/TeaWithLucas), with a focus on making UI lighter & code simpler. I modernized the code a bit (`class`, `let`, `const`, arrow-functions, etc) and got rid of the inline UI (I like it better as a bookmarklet.)

Exports: STL, OBJ, GLB/glTF (meshes + armatures for Blender) and armature-only GLB. A Blender addon turns the GLB into a sorted, rigged and posable character.

More details and all options: [docs](docs/index.md).

## 1. Download a GLB

Open the figure on the website, open the developer console (`F12` > Console) and paste:

```js
// load Herosaver (once per page load)
g = u => fetch(u || 'https://raw.githubusercontent.com/Manufanki/Herosaver/master/dist/herosaver.js').then(r => r.text()).then(eval)

// meshes + armatures for Blender (recommended for the addon)
g().then(() => saveGlb())

// only the armature(s): "<name>_TPose" (bind pose) and "<name>_Pose" (on-screen pose)
g().then(() => saveArmature())

// classic exports
g().then(() => saveStl())    // STL, saveStl(2) subdivides twice
g().then(() => saveObj())    // OBJ
```

Or drag this to your bookmark bar and click it on the page:

```
javascript:(() => fetch('https://raw.githubusercontent.com/Manufanki/Herosaver/master/dist/herosaver.js').then(r => r.text()).then(eval).then(() => saveGlb()))()
```

What `saveGlb()` contains:

- every visible part as its own named mesh, in bind pose (T/A-pose), with metadata for the addon (`herosaver_group`: human, items, baseplate, canine, hawk, ...)
- every skeleton twice: `<name>_TPose` (bind pose) and `<name>_Pose` (the pose you see on screen), only the bones that move geometry; the ~950 face-cage bones are left out
- the site's own skin weights are **not** exported; the addon creates new weights in Blender
- a mirrored companion (e.g. a hawk on the other arm) keeps its mirroring: the removed bone scale is stored as `herosaver_scale` and the addon's pose step puts it back

Useful options (see the [docs](docs/index.md) for all):

```js
g().then(() => saveGlb({ scale: 10 }))              // uniform scale
g().then(() => saveGlb({ exclude: null }))          // keep the face-cage bones
g().then(() => saveArmature({ bones: 'all' }))      // every bone, not only deforming ones
```

## 2. Install the Blender addon

1. Download [`tools/herosaver_blender_addon.py`](tools/herosaver_blender_addon.py) (Blender 4.2 or newer).
2. Blender: *Edit > Preferences > Add-ons >* (v) menu *> Install from Disk...*, pick the file, enable **Herosaver Importer**.
3. It shows up under *File > Import > Herosaver (.glb)* and in the 3D view sidebar (`N`) as the tab **Herosaver**.

## 3. Use the addon

**One Click Solution** (top of the sidebar) picks a GLB and runs every step below on it, then deletes everything the import created except the merged mesh. The **Subdivision** field next to it sets the Subdivision Surface level of every mesh before the merge (also used by step 7). It doesn't run the environment-cube removal of step 2.

The sidebar runs the workflow step by step (every step can be undone with `Ctrl+Z`):

| Step | What it does |
| --- | --- |
| **1. Import GLB** | plain glTF import of a `saveGlb()` file |
| **2. Clean Meshes** | merges vertices by distance, then turns triangles into quads (adjust distance / angles in the operator panel) |
| **3. Sort into Collections** | one collection per part: `human`, `items`, `baseplate` and one per creature (`canine`, `hawk`, ... named after their armatures); removes the helper armature and placeholders; points the `_TPose` bones along their chain (legs downwards); parents rigid parts (eyes, animal teeth, belt items) to their bone |
| **4. Sort Bones** | puts every bone into a bone collection (Core, Ears, Teeth, Eyes, Attach, Twist, Face, Helmet, Skirt, Fat, Muscle, Curves, Thickness, Shape, Toes, Other). Each gets a checkbox: unchecked = hidden and not deforming. Nothing is deleted |
| **5. Bind with Automatic Weights** | each `_TPose` armature gets the meshes of its collection (items go to the human, the base stays static). Ear bones only deform ear meshes, teeth bones only teeth, wing bones only wings (not e.g. `hawkBody`), tail bones only tails, saddle bones only the saddle (and those meshes only follow their own bones); weight that leaks to the other side of the body is removed; held weapons and wings follow their bone rigidly |
| **6. On-screen Pose** | poses the `_TPose` armatures like the `_Pose` armatures (pose mode only, keyed into `<armature>_OnScreenPose`); the rest pose stays the T-pose |
| **7. Merge into One Mesh** | copies every visible mesh (or only the selected ones) as it looks now, armature applied, into a new collection `Herosaver_Merged` and unites them into one manifold mesh (Boolean union, Manifold solver); open parts are closed first (holes filled, open sheets get a thin thickness, the rest a voxel remesh) and the helper copies are deleted. The originals stay untouched |
| **Rest / Pose** | switches between T-pose and pose without changing anything |

Default bone selection in step 4: Ears, Teeth, Eyes, Attach, Core, Twist, Face, Helmet and Other on; Skirt, Fat, Muscle, Curves, Thickness, Shape and Toes off. After changing checkboxes, run step 5 again with **Rebind** enabled (operator panel, bottom left).

Tips:

- Binding goes by collection: move a mesh to another collection before step 5 to bind it to another armature.
- *File > Import > Herosaver (.glb)* does steps 1-3 in one go.
- Your own posed mesh (e.g. a purchased STL): [`tools/blender_rig_stl.py`](tools/blender_rig_stl.py) binds it to the armatures from `saveArmature()`.

## Development

`npm start` runs a local watching dev-server; load it on the site with:

```js
g = u => fetch(u || 'http://localhost:1234/herosaver.js').then(r => r.text()).then(eval)
g().then(() => saveJson())   // scene as JSON
```

`npm run build` writes `dist/herosaver.js` (the pre-commit hook lints and builds).

## todo

- add greasemonkey support back
