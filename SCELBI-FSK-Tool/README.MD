The SCELBI FSK Tool is designed to process audio for use with the SCELBI tape interface. The tool has two main functions:

1. Encode data/text files into a .wav file containing audio that the SCELBI tape interface can read interface

2. Decode .wav files containing audio recorded from the SCELBI tape interface into data/text files

There are three types of data we are expecting to handle:

1. Binary program files contain compiled programs and are represented either in Intel hex format in .hex files or as raw binary in .bin files. To load these on a SCELBI-8B, jump to address 077 370, press run and play the .wav file into the tape interface. To start SCELBAL after it is loaded, jump to address 000 100 and press run. To load a program through MEA, use the R command and play the tape. Please review the MEA manual for writing to tape as this is too complicated for this scope.

2. MEA Editor files typically contain assembly code, but could also contain other notes. These are stored in either .txt, .asm or .src files. The latter two will automatically have all letters converted to upper-case unless the --keep-case argument is specified. To load an editor buffer into MEA, first issue the K command and then issue the E command and play the tape. To write the editor buffer to tape, press record and then issue the W command.

3. SCELBAL files typically contain SCELBAL/BASIC programs, but could also contain other notes. These are stored in either .txt, .bas or .sbl files. The latter two will automatically have all letters converted to upper-case unless the --keep-case argument is specified. To load a program listing into SCELBAL, first issue the SCR command and then issue the LOAD command and play the tape. To write a SCELBAL listing to tape, press record and then issue the SAVE command.

To use the program:
python3 SCELBI_FSK.py <Input_File> <Output_File (Optional)> <Arguments (Optional)>