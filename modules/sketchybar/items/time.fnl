(local sbar (require :sketchybar))
(local defaults (require :defaults))

(fn set-popup [item on]
  (doto item
    (: :set {:popup {:drawing (if on :on :off)}})))

(let [time-item (sbar.add :item
                          {:position :right
                           :update_freq 1
                           :popup {:align :center}
                           :background {:padding_right defaults.bar-padding}})
      date-item (sbar.add :item
                          {:position (.. :popup. time-item.name)
                           :update_freq 60
                           :background {:padding_right defaults.bar-padding
                                        :padding_left defaults.bar-padding}})]
  (doto time-item
    (: :subscribe :routine
       (λ []
         (time-item:set {:label {:string (os.date "%H:%M:%S")}})))
    (: :subscribe :mouse.entered
       (λ []
         (set-popup time-item true)))
    (: :subscribe :mouse.exited
       (λ []
         (set-popup time-item false)))
    (: :subscribe :mouse.exited.global
       (λ []
         (set-popup time-item false))))

  (fn date-update []
    (date-item:set {:label {:string (os.date "%a %d %b")}}))

  (doto date-item
    (: :subscribe :routine date-update)
    (: :subscribe :forced date-update)
    (: :subscribe :mouse.clicked
       (λ []
         (set-popup time-item false)
         (sbar.exec "open -a \"Calendar\""))))
  time-item)
