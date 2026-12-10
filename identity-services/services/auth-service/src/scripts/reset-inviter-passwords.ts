import { initModels } from '@/db';
import { sequelize, closeDatabase } from '@/db/sequalize';
import { resetInviterChosenPasswords } from '@/service/inviter-password-reset.service';
import { logger } from '@/utils/logger';

const readVerifiedBefore = (): Date | undefined => {
    const arg = process.argv.find((a) => a.startsWith('--verified-before='));
    if (!arg) return undefined;
    const date = new Date(arg.slice('--verified-before='.length));
    if (Number.isNaN(date.getTime())) throw new Error('--verified-before is not a valid date');
    return date;
};

const main = async () => {
    await sequelize.authenticate();
    await initModels();
    const result = await resetInviterChosenPasswords({
        dryRun: process.argv.includes('--dry-run'),
        verifiedBefore: readVerifiedBefore(),
    });
    logger.info({ result }, 'reset-inviter-passwords finished');
};

main()
    .then(() => closeDatabase())
    .catch(async (error: unknown) => {
        logger.error(error, 'reset-inviter-passwords failed');
        await closeDatabase();
        process.exitCode = 1;
    });
