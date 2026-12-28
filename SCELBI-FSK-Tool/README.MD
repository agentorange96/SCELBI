The SCELBI FSK Tool is designed to process audio for use with the SCELBI tape interface. The tool has two main functions:

1. Encode data/text files into a .wav file containing audio that the SCELBI tape interface can read interface

2. Decode .wav files containing audio recorded from the SCELBI tape interface into data/text files

There are three types of data we are expecting to handle:

1. Binary program files contain compiled programs and are represented either in Intel hex format in .hex files or as raw binary in .bin files

2. MEA Editor files typically contain assembly code, but could also contain other notes. These are stored in either .txt, .asm or .src files. The latter two will automatically have all letters converted to upper-case unless the --keep-case argument is specified

3. SCELBAL files typically contain SCELBAL/BASIC programs, but could also contain other notes. These are stored in either .txt, .bas or .sbl files. The latter two will automatically have all letters converted to upper-case unless the --keep-case argument is specified

To use the program:
python3 SCELBI_FSK.py <Input_File> <Output_File (Optional)> <Arguments (Optional)>