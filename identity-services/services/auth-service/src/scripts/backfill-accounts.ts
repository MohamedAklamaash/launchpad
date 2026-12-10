import { initModels } from '@/db';
import { sequelize, closeDatabase } from '@/db/sequalize';
import { backfillAccounts } from '@/service/account-backfill.service';
import { logger } from '@/utils/logger';

const main = async () => {
    await sequelize.authenticate();
    await initModels();
    const result = await backfillAccounts();
    logger.info({ result }, 'backfill-accounts finished');
};

main()
    .then(() => closeDatabase())
    .catch(async (error: unknown) => {
        logger.error(error, 'backfill-accounts failed');
        await closeDatabase();
        process.exitCode = 1;
    });
