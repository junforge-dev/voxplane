/* Move one verified app directory. Unlike mv(1), never nest the source
 * inside another directory that appeared during an update or rollback. */
#include <inttypes.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>

int main(int argc, char **argv)
{
    struct stat source;
    char identity[64];
    if (argc != 4 || lstat(argv[1], &source) != 0 || !S_ISDIR(source.st_mode)) {
        fputs("Update directory unavailable.\n", stderr);
        return 1;
    }
    snprintf(identity, sizeof identity, "%ju:%ju", (uintmax_t)source.st_dev, (uintmax_t)source.st_ino);
    if (strcmp(argv[3], identity) != 0) {
        fputs("Update directory changed.\n", stderr);
        return 1;
    }
    if (renamex_np(argv[1], argv[2], RENAME_EXCL) != 0) {
        perror("Cannot move update directory");
        return 1;
    }
    return 0;
}
