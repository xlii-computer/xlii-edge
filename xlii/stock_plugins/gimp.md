---
id: gimp
name: GIMP
style: instrument
description: Image editor — live edits in the open window through its Script-Fu server, each step in GIMP's own undo history
categories: [images, graphics, instrument]
effect: local-system
trust: subscription
risk: act
plan: true
probe:
  binary: gimp
  desktop: gimp
transport:
  kind: tcp
  protocol: script-fu
  host: "127.0.0.1"
  port: "10008"
  process_names: [gimp, gimp-3.0]
  launch: ["gimp", "--batch-interpreter=plug-in-script-fu-eval", "-b", "(plug-in-script-fu-server #:run-mode RUN-NONINTERACTIVE #:ip \"127.0.0.1\" #:port ${XLII_INSTRUMENT_PORT} #:logfile \"\")"]
actions:
  - id: list-images
    description: The images open in GIMP — (number name width height), newest last
    risk: observe
    send: '(map (lambda (i) (list i (car (gimp-image-get-name i)) (car (gimp-image-get-width i)) (car (gimp-image-get-height i)))) (vector->list (car (gimp-get-images))))'
  - id: list-layers
    description: The layers of an image, top first — (number name opacity visible mode)
    risk: observe
    send: '(let* ((ids (vector->list (car (gimp-get-images)))) (img (cond ((> ${image} 0) ${image}) ((null? ids) (error "no image is open in GIMP")) (else (apply max ids))))) (map (lambda (l) (let* ((m (car (gimp-layer-get-mode l)))) (list l (car (gimp-item-get-name l)) (car (gimp-layer-get-opacity l)) (car (gimp-item-get-visible l)) (cond ((= m 28) "normal") ((= m 30) "multiply") ((= m 31) "screen") ((= m 23) "overlay") ((= m 32) "difference") ((= m 33) "add") ((= m 35) "darken") ((= m 36) "lighten") (else (string-append "mode-" (number->string m))))))) (vector->list (car (gimp-image-get-layers img)))))'
    params:
      image: {default: "0", kind: number, description: "Image number from list-images; 0 = the newest"}
  - id: open
    description: Open an image in a new GIMP window
    risk: act
    send: '(let* ((img (car (gimp-file-load RUN-NONINTERACTIVE "${path}")))) (catch #f (gimp-display-new img)) (gimp-displays-flush) (list img (car (gimp-image-get-name img))))'
    params:
      path: {required: true, kind: file, description: "Image file to open"}
  - id: add-layer
    description: Insert an image file as the top layer of the open image. The stack underneath stays
    risk: act
    send: '(let* ((ids (vector->list (car (gimp-get-images)))) (img (cond ((> ${image} 0) ${image}) ((null? ids) (error "no image is open in GIMP")) (else (apply max ids)))) (layer (car (gimp-file-load-layer RUN-NONINTERACTIVE img "${path}")))) (if (> (string-length "${name}") 0) (gimp-item-set-name layer "${name}")) (gimp-image-insert-layer img layer 0 0) (gimp-displays-flush) (list layer (car (gimp-item-get-name layer))))'
    params:
      path: {required: true, kind: file, description: "Image file to stack on top"}
      name: {default: "", description: "Layer name; empty keeps the file's own name"}
      image: {default: "0", kind: number, description: "Image number; 0 = the newest"}
  - id: auto-levels
    description: Stretch the levels of an image (the newest open one unless image is given)
    risk: act
    send: '(let* ((ids (vector->list (car (gimp-get-images)))) (img (cond ((> ${image} 0) ${image}) ((null? ids) (error "no image is open in GIMP")) (else (apply max ids)))) (d (vector-ref (car (gimp-image-get-selected-drawables img)) 0))) (gimp-drawable-levels-stretch d) (gimp-displays-flush) "levels stretched")'
    params:
      image: {default: "0", kind: number, description: "Image number from list-images; 0 = the newest"}
  - id: desaturate
    description: Turn an image grey (luminance)
    risk: act
    send: '(let* ((ids (vector->list (car (gimp-get-images)))) (img (cond ((> ${image} 0) ${image}) ((null? ids) (error "no image is open in GIMP")) (else (apply max ids)))) (d (vector-ref (car (gimp-image-get-selected-drawables img)) 0))) (gimp-drawable-desaturate d DESATURATE-LUMINANCE) (gimp-displays-flush) "desaturated")'
    params:
      image: {default: "0", kind: number, description: "Image number; 0 = the newest"}
  - id: flatten
    description: Collapse the stack onto a background color — fills transparent areas (white by default). The one step that ends the layers
    risk: act
    send: '(let* ((ids (vector->list (car (gimp-get-images)))) (img (cond ((> ${image} 0) ${image}) ((null? ids) (error "no image is open in GIMP")) (else (apply max ids))))) (gimp-context-push) (gimp-context-set-background "${color}") (gimp-image-flatten img) (gimp-context-pop) (gimp-displays-flush) "flattened")'
    params:
      color: {default: "white", description: "A color name (white, black…) or hex (#20a0ff)"}
      image: {default: "0", kind: number, description: "Image number; 0 = the newest"}
  - id: crop-selection
    description: Crop an image to the region the owner marked (the selection)
    risk: act
    send: '(let* ((ids (vector->list (car (gimp-get-images)))) (img (cond ((> ${image} 0) ${image}) ((null? ids) (error "no image is open in GIMP")) (else (apply max ids)))) (b (gimp-selection-bounds img))) (if (= (car b) 0) (error "nothing is selected in GIMP — mark a region first")) (gimp-image-crop img (- (list-ref b 3) (list-ref b 1)) (- (list-ref b 4) (list-ref b 2)) (list-ref b 1) (list-ref b 2)) (gimp-selection-none img) (gimp-displays-flush) (list (car (gimp-image-get-width img)) (car (gimp-image-get-height img))))'
    params:
      image: {default: "0", kind: number, description: "Image number; 0 = the newest"}
  - id: crop
    description: Crop an image to a rectangle (pixels from the top-left)
    risk: act
    send: '(let* ((ids (vector->list (car (gimp-get-images)))) (img (cond ((> ${image} 0) ${image}) ((null? ids) (error "no image is open in GIMP")) (else (apply max ids))))) (gimp-image-crop img ${width} ${height} ${x} ${y}) (gimp-displays-flush) (list (car (gimp-image-get-width img)) (car (gimp-image-get-height img))))'
    params:
      x: {required: true, kind: number, description: "Left edge"}
      y: {required: true, kind: number, description: "Top edge"}
      width: {required: true, kind: number, description: "Width in pixels"}
      height: {required: true, kind: number, description: "Height in pixels"}
      image: {default: "0", kind: number, description: "Image number; 0 = the newest"}
  - id: scale
    description: Resize an image; height 0 keeps the proportions
    risk: act
    send: '(let* ((ids (vector->list (car (gimp-get-images)))) (img (cond ((> ${image} 0) ${image}) ((null? ids) (error "no image is open in GIMP")) (else (apply max ids)))) (w0 (car (gimp-image-get-width img))) (h0 (car (gimp-image-get-height img))) (nh (if (> ${height} 0) ${height} (round (/ (* h0 ${width}) w0))))) (gimp-image-scale img ${width} nh) (gimp-displays-flush) (list (car (gimp-image-get-width img)) (car (gimp-image-get-height img))))'
    params:
      width: {required: true, kind: number, description: "New width in pixels"}
      height: {default: "0", kind: number, description: "New height; 0 keeps the proportions"}
      image: {default: "0", kind: number, description: "Image number; 0 = the newest"}
  - id: rotate
    description: Rotate an image clockwise by 90, 180 or 270 degrees
    risk: act
    send: '(let* ((ids (vector->list (car (gimp-get-images)))) (img (cond ((> ${image} 0) ${image}) ((null? ids) (error "no image is open in GIMP")) (else (apply max ids))))) (gimp-image-rotate img (cond ((= ${degrees} 90) ROTATE-DEGREES90) ((= ${degrees} 180) ROTATE-DEGREES180) ((= ${degrees} 270) ROTATE-DEGREES270) (else (error "rotate by 90, 180 or 270")))) (gimp-displays-flush) (list (car (gimp-image-get-width img)) (car (gimp-image-get-height img))))'
    params:
      degrees: {required: true, kind: number, enum: ["90", "180", "270"], description: "90, 180 or 270"}
      image: {default: "0", kind: number, description: "Image number; 0 = the newest"}
  - id: layer-name
    description: Rename a layer
    risk: act
    send: '(let* ((ids (vector->list (car (gimp-get-images)))) (img (cond ((> ${image} 0) ${image}) ((null? ids) (error "no image is open in GIMP")) (else (apply max ids)))) (layer (cond ((> ${layer} 0) ${layer}) (else (vector-ref (car (gimp-image-get-selected-drawables img)) 0))))) (gimp-item-set-name layer "${name}") (gimp-displays-flush) (list layer (car (gimp-item-get-name layer))))'
    params:
      name: {required: true, description: "The new layer name"}
      layer: {default: "0", kind: number, description: "Layer number from list-layers; 0 = the active layer"}
      image: {default: "0", kind: number, description: "Image number; 0 = the newest"}
  - id: layer-opacity
    description: Set a layer's opacity, 0 to 100
    risk: act
    send: '(let* ((ids (vector->list (car (gimp-get-images)))) (img (cond ((> ${image} 0) ${image}) ((null? ids) (error "no image is open in GIMP")) (else (apply max ids)))) (layer (cond ((> ${layer} 0) ${layer}) (else (vector-ref (car (gimp-image-get-selected-drawables img)) 0))))) (if (or (< ${opacity} 0) (> ${opacity} 100)) (error "opacity is 0 to 100")) (gimp-layer-set-opacity layer ${opacity}) (gimp-displays-flush) (list layer ${opacity}))'
    params:
      opacity: {required: true, kind: number, description: "0 is invisible, 100 is solid"}
      layer: {default: "0", kind: number, description: "Layer number from list-layers; 0 = the active layer"}
      image: {default: "0", kind: number, description: "Image number; 0 = the newest"}
  - id: layer-mode
    description: Set a layer's blend mode
    risk: act
    send: '(let* ((ids (vector->list (car (gimp-get-images)))) (img (cond ((> ${image} 0) ${image}) ((null? ids) (error "no image is open in GIMP")) (else (apply max ids)))) (layer (cond ((> ${layer} 0) ${layer}) (else (vector-ref (car (gimp-image-get-selected-drawables img)) 0))))) (gimp-layer-set-mode layer (cond ((string=? "${mode}" "normal") LAYER-MODE-NORMAL) ((string=? "${mode}" "multiply") LAYER-MODE-MULTIPLY) ((string=? "${mode}" "screen") LAYER-MODE-SCREEN) ((string=? "${mode}" "overlay") LAYER-MODE-OVERLAY) ((string=? "${mode}" "difference") LAYER-MODE-DIFFERENCE) ((string=? "${mode}" "add") LAYER-MODE-ADDITION) ((string=? "${mode}" "darken") LAYER-MODE-DARKEN-ONLY) ((string=? "${mode}" "lighten") LAYER-MODE-LIGHTEN-ONLY) (else (error "mode is normal, multiply, screen, overlay, difference, add, darken or lighten")))) (gimp-displays-flush) "${mode}")'
    params:
      mode: {required: true, enum: ["normal", "multiply", "screen", "overlay", "difference", "add", "darken", "lighten"], description: "normal, multiply, screen, overlay, difference, add, darken or lighten"}
      layer: {default: "0", kind: number, description: "Layer number from list-layers; 0 = the active layer"}
      image: {default: "0", kind: number, description: "Image number; 0 = the newest"}
  - id: layer-show
    description: Show a layer
    risk: act
    send: '(let* ((ids (vector->list (car (gimp-get-images)))) (img (cond ((> ${image} 0) ${image}) ((null? ids) (error "no image is open in GIMP")) (else (apply max ids)))) (layer (cond ((> ${layer} 0) ${layer}) (else (vector-ref (car (gimp-image-get-selected-drawables img)) 0))))) (gimp-item-set-visible layer 1) (gimp-displays-flush) (list layer 1))'
    params:
      layer: {default: "0", kind: number, description: "Layer number from list-layers; 0 = the active layer"}
      image: {default: "0", kind: number, description: "Image number; 0 = the newest"}
  - id: layer-hide
    description: Hide a layer. The stack stays; Ctrl+Z or layer-show brings it back
    risk: act
    send: '(let* ((ids (vector->list (car (gimp-get-images)))) (img (cond ((> ${image} 0) ${image}) ((null? ids) (error "no image is open in GIMP")) (else (apply max ids)))) (layer (cond ((> ${layer} 0) ${layer}) (else (vector-ref (car (gimp-image-get-selected-drawables img)) 0))))) (gimp-item-set-visible layer 0) (gimp-displays-flush) (list layer 0))'
    params:
      layer: {default: "0", kind: number, description: "Layer number from list-layers; 0 = the active layer"}
      image: {default: "0", kind: number, description: "Image number; 0 = the newest"}
  - id: layer-up
    description: Move a layer up, toward the top of the stack
    risk: act
    send: '(let* ((ids (vector->list (car (gimp-get-images)))) (img (cond ((> ${image} 0) ${image}) ((null? ids) (error "no image is open in GIMP")) (else (apply max ids)))) (layer (cond ((> ${layer} 0) ${layer}) (else (vector-ref (car (gimp-image-get-selected-drawables img)) 0))))) (gimp-image-raise-item img layer) (gimp-displays-flush) layer)'
    params:
      layer: {default: "0", kind: number, description: "Layer number from list-layers; 0 = the active layer"}
      image: {default: "0", kind: number, description: "Image number; 0 = the newest"}
  - id: layer-down
    description: Move a layer down, toward the bottom of the stack
    risk: act
    send: '(let* ((ids (vector->list (car (gimp-get-images)))) (img (cond ((> ${image} 0) ${image}) ((null? ids) (error "no image is open in GIMP")) (else (apply max ids)))) (layer (cond ((> ${layer} 0) ${layer}) (else (vector-ref (car (gimp-image-get-selected-drawables img)) 0))))) (gimp-image-lower-item img layer) (gimp-displays-flush) layer)'
    params:
      layer: {default: "0", kind: number, description: "Layer number from list-layers; 0 = the active layer"}
      image: {default: "0", kind: number, description: "Image number; 0 = the newest"}
  - id: export
    description: Write the whole image to a flat file. The extension picks the format (.jpg, .png, .webp…). The stack in the window stays
    risk: act
    send: '(let* ((ids (vector->list (car (gimp-get-images)))) (img (cond ((> ${image} 0) ${image}) ((null? ids) (error "no image is open in GIMP")) (else (apply max ids))))) (gimp-file-save RUN-NONINTERACTIVE img "${path}" -1) "${path}")'
    params:
      path: {required: true, kind: dest, description: "File to write; its folder must exist"}
      image: {default: "0", kind: number, description: "Image number; 0 = the newest"}
  - id: export-layer
    description: Write one layer to its own flat file. The image in the window stays
    risk: act
    send: '(let* ((ids (vector->list (car (gimp-get-images)))) (img (cond ((> ${image} 0) ${image}) ((null? ids) (error "no image is open in GIMP")) (else (apply max ids)))) (layer (cond ((> ${layer} 0) ${layer}) (else (vector-ref (car (gimp-image-get-selected-drawables img)) 0))))) (gimp-edit-copy (vector layer)) (let* ((out (car (gimp-edit-paste-as-new-image)))) (gimp-file-save RUN-NONINTERACTIVE out "${path}" -1) (gimp-image-delete out)) "${path}")'
    params:
      path: {required: true, kind: dest, description: "File to write; its folder must exist"}
      layer: {default: "0", kind: number, description: "Layer number from list-layers; 0 = the active layer"}
      image: {default: "0", kind: number, description: "Image number; 0 = the newest"}
  - id: export-selection
    description: Write the region the owner marked to a flat file. Says so when nothing is marked. The image in the window stays
    risk: act
    send: '(let* ((ids (vector->list (car (gimp-get-images)))) (img (cond ((> ${image} 0) ${image}) ((null? ids) (error "no image is open in GIMP")) (else (apply max ids)))) (b (gimp-selection-bounds img))) (if (= (car b) 0) (error "nothing is selected in GIMP — mark a region first")) (gimp-edit-copy-visible img) (let* ((out (car (gimp-edit-paste-as-new-image)))) (gimp-file-save RUN-NONINTERACTIVE out "${path}" -1) (gimp-image-delete out)) "${path}")'
    params:
      path: {required: true, kind: dest, description: "File to write; its folder must exist"}
      image: {default: "0", kind: number, description: "Image number; 0 = the newest"}
  - id: save-xcf
    description: Save the stack as an XCF. The path ends in .xcf. This is the sitting; a flat export is a different file
    risk: act
    send: '(let* ((ids (vector->list (car (gimp-get-images)))) (img (cond ((> ${image} 0) ${image}) ((null? ids) (error "no image is open in GIMP")) (else (apply max ids)))) (p "${path}") (n (string-length p))) (if (or (< n 4) (not (string=? (substring p (- n 4) n) ".xcf"))) (error "save-xcf writes a .xcf — the stack stays in the window")) (gimp-file-save RUN-NONINTERACTIVE img p -1) p)'
    params:
      path: {required: true, kind: dest, description: "An .xcf path; its folder must exist"}
      image: {default: "0", kind: number, description: "Image number; 0 = the newest"}
---

# GIMP

The window you are looking at is the instrument. GIMP 3 ships `script-fu-server`
as a plug-in: a TCP server inside the running GIMP. Every action is a Script-Fu
call against GIMP's procedure database, and each lands in GIMP's own undo
history — Ctrl+Z is the brake.

**Reaching it.** If GIMP is running with its server on (Filters ▸ Development ▸
Script-Fu ▸ Start Server…, port 10008), xlii attaches to it. If GIMP is not
running, xlii opens it with the server on, in front of you. If GIMP is open
without the server, the refusal says where to switch it on. xlii never closes
a GIMP window: your work is in it.

**Plans, not surprises.** `plan: true` — a seat (Iris) cannot run the edit
actions directly. She proposes the whole edit as one `/play gimp …` line on
the tape; your approve runs it, step by step in the window you are watching.
`list-images` and `list-layers` (observe) she may call herself. She looks
again before every play.

The newest open image is the sitting unless `image=<n>` (from `list-images`)
names another. A layer step uses the active layer unless `layer=<n>` (from
`list-layers`) names one. `add-layer` inserts a file as the top layer and
leaves the stack underneath. `save-xcf` writes a `.xcf` and keeps that stack.
`export` writes a flat file of the whole image and does not flatten the
window. `export-layer` writes the one layer. `export-selection` writes the
region you marked, and says so when nothing is marked. `flatten` is the step
that collapses the stack. Values are passed as Scheme strings or checked
numbers, never as code.
