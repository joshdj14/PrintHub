Files for the boot partition (the small FAT partition on the SD card).

1. Flash Raspberry Pi OS Lite (64-bit) or DietPi with Raspberry Pi Imager.
   In the Imager's settings, set the hostname (printos), enable SSH, and add your
   public key. Root login with a key is recommended. This is the simplest route.
2. Copy the file named "ssh" from this folder onto the boot partition. Its
   presence turns SSH on at first boot. It is empty on purpose.
3. Boot the Pi and connect with SSH. Clone the repository, then:
      cp installer/printos.env.example /etc/printos/printos.env   (after mkdir -p /etc/printos)
      edit /etc/printos/printos.env and replace CHANGE_ME with the database password
      sudo bash installer/install.sh

Do not put passwords, keys or the database URL in this folder. It is copied to
the SD card in plain text.

Not tested on a real SD card or a fresh image yet. Only the installer was run,
on the test Pi, which was already set up by hand.
