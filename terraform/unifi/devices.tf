# The attic AP's 2.4GHz radio is pinned off channel 1: that channel overlaps
# Zigbee channel 11 and drove MAC_CHANNEL_ACCESS_FAILURE on the coordinator.
# Only the declared band is managed; the provider preserves the others.

import {
  to = unifi_device.attic_ap
  id = "d0:21:f9:47:d9:9c"
}

resource "unifi_device" "attic_ap" {
  mac               = "d0:21:f9:47:d9:9c"
  name              = "Attic (U6 Lite)"
  allow_adoption    = false
  forget_on_destroy = false

  radio {
    name          = "ng"
    channel       = "6"
    ht            = 20
    tx_power_mode = "auto"
  }
}
