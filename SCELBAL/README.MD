This is a patch for SCELBAL to enable SAVE & LOAD commands on a SCELBI-8B. The commands exist in SCELBAL by default, but the user is expected to implement them. This is the implementation.

This implementation is based on how MEA stores its editor buffer to tape. In fact, you could in theory save from MEA and load into SCELBAL or save from SCELBAL and load into MEA if you really wanted to.

There are two methods to applying this patch. Firstly, you can merge SCELBAL_TAPE.hex into your SCELBAL Intel hex file. Or secondly, you can load SCELBAL and then load this patch. A SCELBAL_TAPE.wav is supplied for the latter.

This will work with both the original and "faster" SCELBAL versions, but will not work with Tiny SCELBAL.

This does use slightly more memory and reduces program space from 4608 words to 4352 words.