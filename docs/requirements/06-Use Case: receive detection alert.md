## Use case: Receive Detection Alert

**Primary Actor:** 
Park Ranger

**Supporting Actor:** 
Animal Detection System

**Precondition:** 
The MLDS control program is operating and able to receive alert messages.

**Trigger:** 
The MLDS receives an alert message from the animal detection system.

### Main

1. The animal detection system sends an alert message to the MLDS.
2. The MLDS receives the alert message.
3. The MLDS sounds an alarm.
4. The park ranger reviews the alert.
5. The park ranger turns off the alarm.
6. The MLDS stops the alarm.

**Postcondition:** 
The alarm is turned off, and the alert has been received by the MLDS.


The phone/BirdNET prototype boundary and treatment of alerts received while the alarm is suppressed require confirmation.


## Prototype Input and Implementation Status

The prototype supports uploaded audio and phone-microphone input, with preprocessing, BirdNET analysis, and configured confidence filtering. These capabilities support the prototype detection workflow. Model confidence and sound strength represent different information and must not be treated as interchangeable.

This end-to-end use case remains Partially implemented. The reviewed VPDevelopment implementation connects alarm activation, looping siren audio, and ranger shutoff to the interface. Alarm activation, continued playback, and shutoff require execution verification.

Location-based alarm suppression is connected to the prototype flow. After ranger shutoff, reactivation must follow the requirement for another separate noise at a different location. The code's 3-meter separation threshold is an implementation choice, separate from the 3-meter location-accuracy requirement.
